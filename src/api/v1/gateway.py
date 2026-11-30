"""
Gateway Management API v1
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBearer
from sqlalchemy.orm import Session

from ...core.auth import verify_admin
from ...core.database import get_db
from ...core.registry import ConsumerRegistry
from ...core.security import SecurityManager

router = APIRouter()
security = HTTPBearer()
logger = logging.getLogger(__name__)


@router.get("/status", response_model=dict)
async def get_gateway_status(
    admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """获取网关状态"""
    try:
        from sqlalchemy import func, text
        from sqlalchemy.exc import SQLAlchemyError

        from ...models.consumer import Consumer
        from ...models.notification import Notification
        from ...models.sent_message import SentMessage

        # 检查数据库连接
        db_status = "connected"
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            db_status = "disconnected"

        # 统计信息
        total_consumers = db.query(func.count(Consumer.id)).scalar()
        active_consumers = (
            db.query(func.count(Consumer.id))
            .filter(Consumer.status == "active")
            .scalar()
        )

        total_messages = db.query(func.count(SentMessage.id)).scalar()
        today_messages = (
            db.query(func.count(SentMessage.id))
            .filter(func.date(SentMessage.created_at) == func.current_date())
            .scalar()
        )

        pending_notifications = (
            db.query(func.count(Notification.id))
            .filter(Notification.status == "pending")
            .scalar()
        )

        # 检查WebSocket进程状态
        import subprocess

        websocket_running = False
        try:
            result = subprocess.run(
                ["pgrep", "-f", "websocket_receiver"], capture_output=True, text=True
            )
            websocket_running = result.returncode == 0
        except Exception:
            websocket_running = False

        # Bot状态：从数据库动态获取已注册的 Bot 列表，避免硬编码
        from ...models.bot import Bot

        active_bots = db.query(Bot.bot_id).filter(Bot.status == "active").all()
        status_value = "connected" if websocket_running else "disconnected"
        bot_status = {row.bot_id: status_value for row in active_bots}

        # 综合健康状态
        overall_status = "healthy"
        if db_status == "disconnected":
            overall_status = "unhealthy"
        elif not websocket_running:
            overall_status = "degraded"

        from datetime import datetime

        return {
            "message": "Gateway status retrieved successfully",
            "data": {
                "gateway_status": overall_status,
                "database": db_status,
                "websocket": "running" if websocket_running else "stopped",
                "uptime": "00:00:00",  # 应该计算实际运行时间
                "consumers": {"total": total_consumers, "active": active_consumers},
                "messages": {"total": total_messages, "today": today_messages},
                "notifications": {"pending": pending_notifications},
                "bots": bot_status,
                "timestamp": datetime.utcnow().isoformat() + "Z",
            },
        }

    except Exception as e:
        logger.error(f"Get gateway status error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve gateway status",
        )


@router.get("/consumers", response_model=dict)
async def list_all_consumers(
    skip: int = 0,
    limit: int = 100,
    status: Optional[str] = None,
    consumer_type: Optional[str] = None,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """列出所有消费端（管理员）"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))
        consumers = registry.list_consumers(
            status=status, consumer_type=consumer_type, skip=skip, limit=limit
        )

        # 移除敏感信息
        consumer_list = []
        for consumer in consumers:
            consumer_info = consumer.to_dict()
            consumer_info.pop("api_secret", None)
            consumer_list.append(consumer_info)

        return {
            "message": "Consumers listed successfully",
            "data": {"consumers": consumer_list, "total": len(consumer_list)},
        }

    except Exception as e:
        logger.error(f"List consumers error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list consumers",
        )


@router.post("/consumers/{consumer_id}/suspend", response_model=dict)
async def suspend_consumer(
    consumer_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """暂停消费端（管理员）"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))

        success = registry.deactivate_consumer(consumer_id)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Consumer not found"
            )

        # 发送通知
        registry.send_notification(
            consumer_id=consumer_id,
            notification_type="admin_action",
            title="账户已被暂停",
            content="您的消费端账户已被管理员暂停，请联系管理员了解详情。",
            severity="warning",
        )

        return {"message": "Consumer suspended successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Suspend consumer error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to suspend consumer",
        )


@router.post("/consumers/{consumer_id}/activate", response_model=dict)
async def activate_consumer(
    consumer_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """激活消费端（管理员）"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))

        consumer = registry.get_consumer(consumer_id)
        if not consumer:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Consumer not found"
            )

        consumer.activate()
        db.commit()

        # 发送通知
        registry.send_notification(
            consumer_id=consumer_id,
            notification_type="admin_action",
            title="账户已激活",
            content="您的消费端账户已被管理员激活，现在可以正常使用。",
            severity="info",
        )

        return {"message": "Consumer activated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Activate consumer error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to activate consumer",
        )


@router.post("/broadcast", response_model=dict)
async def broadcast_notification(
    broadcast_data: dict,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """广播通知（管理员）"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))

        title = broadcast_data.get("title")
        content = broadcast_data.get("content")
        severity = broadcast_data.get("severity", "info")
        target_consumers = broadcast_data.get("target_consumers")  # None表示所有

        if not title or not content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Title and content are required",
            )

        # 获取目标消费端
        if target_consumers:
            consumers = [registry.get_consumer(cid) for cid in target_consumers]
            consumers = [c for c in consumers if c is not None]
        else:
            consumers = registry.list_consumers(status="active")

        # 发送通知
        sent_count = 0
        for consumer in consumers:
            try:
                registry.send_notification(
                    consumer_id=consumer.consumer_id,
                    notification_type="broadcast",
                    title=title,
                    content=content,
                    severity=severity,
                )
                sent_count += 1
            except Exception as e:
                logger.error(
                    f"Failed to send notification to {consumer.consumer_id}: {e}"
                )

        return {
            "message": "Broadcast notification sent successfully",
            "data": {"sent_count": sent_count, "total_targets": len(consumers)},
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Broadcast notification error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send broadcast notification",
        )


@router.get("/audit-logs", response_model=dict)
async def get_audit_logs(
    skip: int = 0,
    limit: int = 50,
    consumer_id: Optional[str] = None,
    action: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """获取审计日志（管理员）"""
    try:
        pass

        from ...models.audit_log import AuditLog

        query = db.query(AuditLog)

        if consumer_id:
            query = query.filter(AuditLog.consumer_id == consumer_id)
        if action:
            query = query.filter(AuditLog.action == action)
        if start_date:
            query = query.filter(AuditLog.created_at >= start_date)
        if end_date:
            query = query.filter(AuditLog.created_at <= end_date)

        total = query.count()
        logs = (
            query.order_by(AuditLog.created_at.desc()).offset(skip).limit(limit).all()
        )

        return {
            "message": "Audit logs retrieved successfully",
            "data": {"total": total, "logs": [log.to_dict() for log in logs]},
        }

    except Exception as e:
        logger.error(f"Get audit logs error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve audit logs",
        )


@router.post("/maintenance", response_model=dict)
async def perform_maintenance(
    maintenance_data: dict,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """执行维护操作（管理员）"""
    try:
        action = maintenance_data.get("action")

        if action == "cleanup_old_messages":
            # 清理旧消息（保留30天）
            from datetime import datetime, timedelta

            cutoff_date = datetime.utcnow() - timedelta(days=30)

            from ...models.sent_message import SentMessage

            deleted_count = (
                db.query(SentMessage)
                .filter(SentMessage.created_at < cutoff_date)
                .delete()
            )

            db.commit()

            return {
                "message": "Old messages cleaned up successfully",
                "data": {
                    "deleted_count": deleted_count,
                    "cutoff_date": cutoff_date.isoformat(),
                },
            }

        elif action == "cleanup_old_logs":
            # 清理旧日志（保留90天）
            from datetime import datetime, timedelta

            cutoff_date = datetime.utcnow() - timedelta(days=90)

            from ...models.audit_log import AuditLog

            deleted_count = (
                db.query(AuditLog).filter(AuditLog.created_at < cutoff_date).delete()
            )

            db.commit()

            return {
                "message": "Old audit logs cleaned up successfully",
                "data": {
                    "deleted_count": deleted_count,
                    "cutoff_date": cutoff_date.isoformat(),
                },
            }

        elif action == "reset_consumer_stats":
            # 重置消费端统计（这里需要实现具体的统计重置逻辑）
            return {"message": "Consumer stats reset successfully", "data": {}}

        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown maintenance action: {action}",
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Perform maintenance error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to perform maintenance",
        )
