"""
Consumer Registry Service for Astra Gateway
Manages consumer registration, authentication, and authorization
"""

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import and_
from sqlalchemy.orm import Session

from ..models.audit_log import AuditLog
from ..models.consumer import Consumer
from ..models.notification import Notification
from ..models.sent_message import SentMessage
from .masking import mask_api_key
from .security import SecurityManager

logger = logging.getLogger(__name__)


class ConsumerRegistry:
    """消费端注册服务"""

    def __init__(self, db_session: Session, security_manager: SecurityManager):
        self.db = db_session
        self.security = security_manager

    def register_consumer(
        self,
        name: str,
        consumer_type: str,
        owner_name: str,
        owner_email: str,
        description: Optional[str] = None,
        webhook_url: Optional[str] = None,
        permissions: Optional[List[str]] = None,
        rate_limit: Optional[int] = None,
        created_by: Optional[str] = None,
    ) -> Consumer:
        """注册新的消费端"""

        # 验证输入
        if not name or not consumer_type or not owner_email:
            raise ValueError("Name, type, and owner email are required")

        # 检查是否已存在同名消费端
        existing = self.db.query(Consumer).filter(Consumer.name == name).first()
        if existing:
            raise ValueError(f"Consumer with name '{name}' already exists")

        # 创建消费端
        consumer = Consumer(
            name=name,
            description=description,
            type=consumer_type,
            owner_name=owner_name,
            owner_email=owner_email,
            webhook_url=webhook_url,
            permissions=permissions or [],
            rate_limit=rate_limit or 100,
            created_by=created_by,
        )

        try:
            self.db.add(consumer)
            self.db.commit()
            self.db.refresh(consumer)

            # 记录审计日志
            self._log_audit_event(
                consumer_id=consumer.consumer_id,
                action="consumer_registered",
                resource_type="consumer",
                resource_id=consumer.consumer_id,
                details={
                    "name": name,
                    "type": consumer_type,
                    "owner_email": owner_email,
                },
                created_by=created_by,
            )

            logger.info(f"Consumer registered: {consumer.consumer_id} ({name})")

            # 发送注册通知
            self._send_registration_notification(consumer)

            return consumer

        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to register consumer: {e}")
            raise

    def authenticate_consumer(
        self, api_key: str, api_secret: str
    ) -> Optional[Consumer]:
        """验证消费端凭据"""

        consumer = (
            self.db.query(Consumer)
            .filter(Consumer.api_key == api_key, Consumer.status == "active")
            .first()
        )

        if not consumer:
            logger.warning(
                "Authentication failed: invalid API key or inactive consumer"
            )
            return None

        if not consumer.verify_api_secret(api_secret):
            logger.warning(
                f"Authentication failed: invalid API secret for consumer {consumer.consumer_id}"
            )
            return None

        # 更新最后访问时间
        consumer.update_last_accessed()
        self.db.commit()

        logger.info(f"Consumer authenticated: {consumer.consumer_id}")
        return consumer

    def get_consumer(self, consumer_id: str) -> Optional[Consumer]:
        """获取消费端信息"""
        return (
            self.db.query(Consumer).filter(Consumer.consumer_id == consumer_id).first()
        )

    def get_consumer_by_api_key(self, api_key: str) -> Optional[Consumer]:
        """通过API Key获取消费端"""
        return self.db.query(Consumer).filter(Consumer.api_key == api_key).first()

    def list_consumers(
        self,
        status: Optional[str] = None,
        consumer_type: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> List[Consumer]:
        """列出消费端"""

        query = self.db.query(Consumer)

        if status:
            query = query.filter(Consumer.status == status)
        if consumer_type:
            query = query.filter(Consumer.type == consumer_type)

        return query.offset(skip).limit(limit).all()

    def update_consumer(self, consumer_id: str, **updates) -> Optional[Consumer]:
        """更新消费端信息（H03 安全修复：字段白名单）"""

        # H03 修复：仅允许更新安全字段，防止 Mass Assignment 提权
        ALLOWED_FIELDS = {
            "name",
            "description",
            "webhook_url",
            "owner_name",
            "owner_email",
        }

        consumer = self.get_consumer(consumer_id)
        if not consumer:
            return None

        # 过滤非法字段
        safe_updates = {k: v for k, v in updates.items() if k in ALLOWED_FIELDS}
        rejected_fields = set(updates.keys()) - ALLOWED_FIELDS
        if rejected_fields:
            logger.warning(
                f"update_consumer rejected fields: {rejected_fields} for {consumer_id}"
            )

        # 记录旧值用于审计
        old_values = {}
        for key in safe_updates:
            if hasattr(consumer, key):
                old_values[key] = getattr(consumer, key)

        # 更新字段
        for key, value in safe_updates.items():
            if hasattr(consumer, key):
                setattr(consumer, key, value)

        try:
            self.db.commit()
            self.db.refresh(consumer)

            # 记录审计日志
            self._log_audit_event(
                consumer_id=consumer_id,
                action="consumer_updated",
                resource_type="consumer",
                resource_id=consumer_id,
                old_values=old_values,
                new_values=updates,
            )

            logger.info(f"Consumer updated: {consumer_id}")
            return consumer

        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to update consumer {consumer_id}: {e}")
            raise

    def deactivate_consumer(self, consumer_id: str) -> bool:
        """停用消费端"""
        consumer = self.get_consumer(consumer_id)
        if not consumer:
            return False

        consumer.deactivate()
        try:
            self.db.commit()

            # 记录审计日志
            self._log_audit_event(
                consumer_id=consumer_id,
                action="consumer_deactivated",
                resource_type="consumer",
                resource_id=consumer_id,
            )

            logger.info(f"Consumer deactivated: {consumer_id}")
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to deactivate consumer {consumer_id}: {e}")
            return False

    def delete_consumer(self, consumer_id: str) -> bool:
        """删除消费端（含关联记录清理）

        关联表（notifications/received_messages/sent_messages/gateway_sessions）
        对 consumer_id 有 NOT NULL 外键约束且无级联，需显式清理，否则触发约束违规。
        """
        consumer = self.get_consumer(consumer_id)
        if not consumer:
            return False

        try:
            # 记录审计日志（在删除关联之前，保留审计痕迹）
            self._log_audit_event(
                consumer_id=consumer_id,
                action="consumer_deleted",
                resource_type="consumer",
                resource_id=consumer_id,
                details={"name": consumer.name, "type": consumer.type},
            )

            # 清理关联记录（外键 NOT NULL 无级联，不清理会触发约束违规）
            from src.models.gateway_session import GatewaySession
            from src.models.notification import Notification
            from src.models.received_message import ReceivedMessage
            from src.models.sent_message import SentMessage

            for Model in (Notification, ReceivedMessage, SentMessage, GatewaySession):
                self.db.query(Model).filter(Model.consumer_id == consumer_id).delete(
                    synchronize_session=False
                )

            self.db.delete(consumer)
            self.db.commit()

            logger.info(f"Consumer deleted: {consumer_id}")
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to delete consumer {consumer_id}: {e}")
            return False

    def validate_consumer_access(
        self, consumer: Consumer, bot_id: str, permission: str
    ) -> bool:
        """验证消费端访问权限

        权限检查策略（迁移012后）：
        Bot.owner_consumer_id == consumer.consumer_id 即授权
        """

        # 检查消费端状态
        if consumer.status != "active":
            logger.warning(f"Consumer {consumer.consumer_id} is not active")
            return False

        # 检查 Bot.owner_consumer_id
        from src.models.bot import Bot

        bot = self.db.query(Bot).filter(Bot.bot_id == bot_id).first()
        if not bot:
            logger.warning(f"Bot {bot_id} not found")
            return False

        # Bot 的 owner 可以访问
        if bot.owner_consumer_id == consumer.consumer_id:
            return True

        logger.warning(f"Consumer {consumer.consumer_id} cannot access bot {bot_id}")
        return False

    def record_message(
        self, consumer_id: str, message_data: Dict[str, Any]
    ) -> SentMessage:
        """记录发送的消息（存储到 sent_messages 表）"""

        message = SentMessage(consumer_id=consumer_id, **message_data)

        try:
            self.db.add(message)
            self.db.commit()
            self.db.refresh(message)

            logger.info(f"Message recorded: {message.message_id}")
            return message

        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to record message: {e}")
            raise

    def send_notification(
        self,
        consumer_id: str,
        notification_type: str,
        title: str,
        content: str,
        severity: str = "info",
    ) -> Notification:
        """发送通知"""

        notification = Notification(
            consumer_id=consumer_id,
            notification_type=notification_type,
            title=title,
            content=content,
            severity=severity,
        )

        try:
            self.db.add(notification)
            self.db.commit()
            self.db.refresh(notification)

            logger.info(f"Notification created: {notification.notification_id}")
            return notification

        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to create notification: {e}")
            raise

    def get_consumer_stats(self, consumer_id: str) -> Dict[str, Any]:
        """获取消费端统计信息"""

        # 消息统计（H06 修复：Message → SentMessage）
        total_messages = (
            self.db.query(SentMessage)
            .filter(SentMessage.consumer_id == consumer_id)
            .count()
        )

        sent_messages = (
            self.db.query(SentMessage)
            .filter(
                and_(
                    SentMessage.consumer_id == consumer_id, SentMessage.status == "sent"
                )
            )
            .count()
        )

        failed_messages = (
            self.db.query(SentMessage)
            .filter(
                and_(
                    SentMessage.consumer_id == consumer_id,
                    SentMessage.status == "failed",
                )
            )
            .count()
        )

        # 通知统计
        total_notifications = (
            self.db.query(Notification)
            .filter(Notification.consumer_id == consumer_id)
            .count()
        )

        # 最近活动时间
        consumer = self.get_consumer(consumer_id)
        last_accessed = consumer.last_accessed_at if consumer else None

        return {
            "total_messages": total_messages,
            "sent_messages": sent_messages,
            "failed_messages": failed_messages,
            "total_notifications": total_notifications,
            "last_accessed_at": last_accessed.isoformat() if last_accessed else None,
            "success_rate": sent_messages / total_messages if total_messages > 0 else 0,
        }

    def _log_audit_event(
        self,
        consumer_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        details: Optional[Dict] = None,
        old_values: Optional[Dict] = None,
        new_values: Optional[Dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
        session_id: Optional[str] = None,
        created_by: Optional[str] = None,
    ):
        """记录审计事件"""

        audit_log = AuditLog(
            consumer_id=consumer_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            action_details=details,
            old_values=old_values,
            new_values=new_values,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            session_id=session_id,
        )

        try:
            self.db.add(audit_log)
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to log audit event: {e}")

    def _send_registration_notification(self, consumer: Consumer):
        """发送注册通知"""
        try:
            self.send_notification(
                consumer_id=consumer.consumer_id,
                notification_type="registration",
                title="消费端注册成功",
                content=f"您的消费端 '{consumer.name}' 已成功注册。API Key: {mask_api_key(consumer.api_key)}",
                severity="info",
            )
        except Exception as e:
            logger.error(f"Failed to send registration notification: {e}")
