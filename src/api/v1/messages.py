"""
Message API v1
"""

import json
import logging
from pathlib import Path
from typing import Literal, Optional, Union

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import and_
from sqlalchemy.orm import Session

from ...config.channel_config import get_channel_config
from ...core.database import get_db
from ...core.registry import ConsumerRegistry
from ...core.security import SecurityManager
from ...models.consumer import Consumer
from ...models.sent_message import SentMessage
from ...services.dispatch_errors import (
    ContentTooLargeError,
    DeliveryError,
    DispatchError,
)
from ...services.message_dispatcher import (
    DispatchRequest,
    DispatchSource,
    MessageDispatcher,
)

router = APIRouter()
security = HTTPBearer()
logger = logging.getLogger(__name__)


# Pydantic 请求模型
class SendMessageRequest(BaseModel):
    """发送消息请求模型"""

    bot_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="目标 Bot ID",
    )
    message_type: Literal["text", "card", "file"] = Field(
        ...,
        description="消息类型，允许值: text, card, file",
    )
    content: Union[str, dict] = Field(
        ...,
        description="消息内容，text 类型为字符串，card 类型可为 JSON 字符串或字典",
    )
    chat_id: Optional[str] = Field(
        None,
        max_length=256,
        description="目标会话 ID",
    )
    thread_id: Optional[str] = Field(
        None,
        max_length=256,
        description="目标话题 ID",
    )
    sender_id: Optional[str] = Field(
        None,
        max_length=256,
        description="发送者 ID",
    )
    raw_content: Optional[str] = Field(
        None,
        description="原始内容（用于审计留存）",
    )
    file_path: Optional[str] = Field(
        None,
        max_length=1024,
        description="文件路径（file 类型消息必填）",
    )


class SendDocRequest(BaseModel):
    """同步本地 Markdown 为飞书文档（同一文件始终映射同一文档）"""

    bot_id: str = Field(..., min_length=1, max_length=128, description="目标 Bot ID")
    file_path: str = Field(
        ...,
        min_length=1,
        max_length=1024,
        description="本地 md 绝对路径（文件↔文档映射键，不要求网关可读）",
    )
    content: str = Field(..., min_length=1, description="md 全文内容")
    title: Optional[str] = Field(None, max_length=100, description="文档标题")
    chat_id: Optional[str] = Field(
        None, max_length=256, description="接收链接消息的会话 ID"
    )
    notify: bool = Field(True, description="是否推送文档链接消息到会话")


async def verify_api_key(
    x_api_key: str = Header(...),
    x_api_secret: str = Header(...),
    db: Session = Depends(get_db),
) -> Consumer:
    """验证API密钥"""
    try:
        security_manager = SecurityManager(db)
    except RuntimeError as e:
        logger.error(f"SecurityManager initialization failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service configuration error",
        )

    try:
        registry = ConsumerRegistry(db, security_manager)
        consumer = registry.authenticate_consumer(x_api_key, x_api_secret)
        if not consumer:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API credentials",
            )

        # 检查速率限制
        if not security_manager.check_rate_limit(consumer.consumer_id, x_api_key):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded",
            )

        return consumer
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"API key verification error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal authentication error",
        )


@router.post("/send", response_model=dict)
async def send_message(
    message_data: SendMessageRequest,
    request: Request,
    consumer: Consumer = Depends(verify_api_key),
    db: Session = Depends(get_db),
):
    """发送消息（通过 MessageDispatcher 统一分发）"""
    try:
        security_manager = SecurityManager(db)
        registry = ConsumerRegistry(db, security_manager)

        # 验证权限（认证已由 verify_api_key 完成）
        if not registry.validate_consumer_access(
            consumer, message_data.bot_id, "send_message"
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
            )

        # 构建分发请求（不可变对象）
        dispatch_request = DispatchRequest(
            bot_id=message_data.bot_id,
            message_type=message_data.message_type,
            content=message_data.content,
            consumer_id=consumer.consumer_id,
            source=DispatchSource.REST_API,
            chat_id=message_data.chat_id,
            thread_id=message_data.thread_id,
            file_path=message_data.file_path,
            sender_id=message_data.sender_id,
            raw_content=message_data.raw_content,
            ip_address=request.client.host,
            user_agent=request.headers.get("user-agent"),
            request_id=request.headers.get("x-request-id"),
        )

        # 通过 MessageDispatcher 统一分发
        dispatcher = MessageDispatcher(registry, security_manager, db)
        result = dispatcher.dispatch(dispatch_request)

        return {
            "message": "Message sent successfully",
            "data": {
                "message_id": result.message_id,
                "status": result.status,
                "platform_message_id": result.platform_message_id,
                "sent_at": result.sent_at.isoformat() if result.sent_at else None,
            },
        }

    except HTTPException:
        raise
    except ContentTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Message content too large"
        )
    except DeliveryError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Feishu Delivery Error: {e.message}",
        )
    except DispatchError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=e.message)
    except Exception as e:
        logger.error(f"Send message error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send message",
        )


@router.post("/send_doc", response_model=dict)
async def send_doc(
    doc_data: SendDocRequest,
    request: Request,
    consumer: Consumer = Depends(verify_api_key),
    db: Session = Depends(get_db),
):
    """同步本地 Markdown 为飞书文档并推送链接（同文件原地更新，链接不变）"""
    try:
        security_manager = SecurityManager(db)
        registry = ConsumerRegistry(db, security_manager)

        if not registry.validate_consumer_access(
            consumer, doc_data.bot_id, "send_message"
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
            )

        # 解析 Bot 渠道凭证（env: FEISHU_APP_ID_{SUFFIX} / FEISHU_APP_ID）
        try:
            credentials = get_channel_config().get_bot_credentials(doc_data.bot_id)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

        # 同步 md → 飞书文档（首次创建入指定文件夹，之后原地重写）
        from ...services.feishu_doc_service import FeishuDocError, FeishuDocService

        doc_service = FeishuDocService(
            app_id=credentials.app_id, app_secret=credentials.app_secret
        )
        try:
            result = doc_service.sync_content(
                file_key=doc_data.file_path,
                title=doc_data.title or "",
                md_content=doc_data.content,
            )
        except FeishuDocError as e:
            logger.error(f"Send doc sync error: {e}")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Feishu Doc Error: {e}"
            )

        # 推送文档链接消息（复用 dispatcher，正常落 SentMessage 审计）
        dispatch_status = None
        if doc_data.notify and doc_data.chat_id:
            title = doc_data.title or Path(doc_data.file_path).stem
            marker = "🆕 已创建" if result["created"] else "🔄 已更新"
            if not result["link_stable"]:
                marker = "⚠️ 链接变更（原文档失效已重建）"
            dispatch_request = DispatchRequest(
                bot_id=doc_data.bot_id,
                message_type="text",
                content=f"📄 {title} {marker}\n{result['url']}",
                consumer_id=consumer.consumer_id,
                source=DispatchSource.REST_API,
                chat_id=doc_data.chat_id,
                ip_address=request.client.host,
                user_agent=request.headers.get("user-agent"),
                request_id=request.headers.get("x-request-id"),
            )
            dispatcher = MessageDispatcher(registry, security_manager, db)
            dispatch_result = dispatcher.dispatch(dispatch_request)
            dispatch_status = dispatch_result.status

        return {
            "message": "Doc synced successfully",
            "data": {
                "doc_id": result["doc_id"],
                "doc_url": result["url"],
                "created": result["created"],
                "link_stable": result["link_stable"],
                "notify_status": dispatch_status,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Send doc error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to sync doc",
        )


@router.get("/history", response_model=dict)
async def get_message_history(
    skip: int = 0,
    limit: int = 50,
    bot_id: Optional[str] = None,
    status: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    consumer: Consumer = Depends(verify_api_key),
    db: Session = Depends(get_db),
):
    """获取消息历史"""
    try:
        query = db.query(SentMessage).filter(
            SentMessage.consumer_id == consumer.consumer_id
        )

        if bot_id:
            query = query.filter(SentMessage.bot_id == bot_id)
        if status:
            query = query.filter(SentMessage.status == status)
        if start_date:
            query = query.filter(SentMessage.created_at >= start_date)
        if end_date:
            query = query.filter(SentMessage.created_at <= end_date)

        total = query.count()
        messages = (
            query.order_by(SentMessage.created_at.desc())
            .offset(skip)
            .limit(limit)
            .all()
        )

        return {
            "message": "Message history retrieved successfully",
            "data": {"total": total, "messages": [msg.to_dict() for msg in messages]},
        }

    except Exception as e:
        logger.error(f"Get message history error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve message history",
        )


@router.get("/{message_id}", response_model=dict)
async def get_message_detail(
    message_id: str,
    consumer: Consumer = Depends(verify_api_key),
    db: Session = Depends(get_db),
):
    """获取消息详情"""
    try:
        message = (
            db.query(SentMessage)
            .filter(
                and_(
                    SentMessage.message_id == message_id,
                    SentMessage.consumer_id == consumer.consumer_id,
                )
            )
            .first()
        )

        if not message:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Message not found"
            )

        return {
            "message": "Message detail retrieved successfully",
            "data": message.to_dict(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get message detail error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve message detail",
        )


@router.post("/{message_id}/retry", response_model=dict)
async def retry_message(
    message_id: str,
    consumer: Consumer = Depends(verify_api_key),
    db: Session = Depends(get_db),
):
    """重试发送消息（通过 MessageDispatcher 统一分发）"""
    try:
        from sqlalchemy import and_

        message = (
            db.query(SentMessage)
            .filter(
                and_(
                    SentMessage.message_id == message_id,
                    SentMessage.consumer_id == consumer.consumer_id,
                )
            )
            .first()
        )

        if not message:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Message not found"
            )

        if not message.can_retry():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Message cannot be retried",
            )

        # 增加重试计数（保留原有的重试状态管理）
        message.increment_retry()

        # 通过 MessageDispatcher 统一投递（重试场景：跳过幂等检查和审计，
        # 禁止重复记录消息，只使用 _deliver + _handle_result 逻辑）
        security_manager = SecurityManager(db)
        registry = ConsumerRegistry(db, security_manager)
        dispatcher = MessageDispatcher(registry, security_manager, db)

        # 直接调用内部投递方法：清理内容 -> 投递 -> 处理结果
        sanitized_content = dispatcher._sanitize_content(
            message.message_type, message.content
        )
        send_result = dispatcher._deliver(
            message.bot_id,
            message.message_type,
            sanitized_content,
            message.target_chat_id,
            getattr(message, "file_path", None),
        )

        # 处理投递结果
        if not send_result or not send_result.success:
            error_msg = (
                send_result.error_message
                if send_result
                else "Feishu API Delivery Failed"
            )
            message.mark_as_failed(error_msg)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Feishu Delivery Error: {error_msg}",
            )

        # 发送成功：更新消息状态
        platform_message_id = getattr(send_result, "platform_message_id", None)
        message.mark_as_sent(feishu_message_id=platform_message_id)
        if platform_message_id:
            message.raw_content = json.dumps(
                {"platform_message_id": platform_message_id}
            )
        db.commit()

        return {
            "message": "Message retry initiated successfully",
            "data": {
                "message_id": message.message_id,
                "status": message.status,
                "retry_count": message.retry_count,
            },
        }

    except HTTPException:
        raise
    except DeliveryError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Feishu Delivery Error: {e.message}",
        )
    except DispatchError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=e.message)
    except Exception as e:
        logger.error(f"Retry message error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retry message",
        )


@router.get("/stats/summary", response_model=dict)
async def get_message_stats(
    consumer: Consumer = Depends(verify_api_key), db: Session = Depends(get_db)
):
    """获取消息统计摘要"""
    try:
        from sqlalchemy import and_, func

        # 总消息数
        total_messages = (
            db.query(func.count(SentMessage.id))
            .filter(SentMessage.consumer_id == consumer.consumer_id)
            .scalar()
        )

        # 各状态消息数
        status_counts = (
            db.query(SentMessage.status, func.count(SentMessage.id).label("count"))
            .filter(SentMessage.consumer_id == consumer.consumer_id)
            .group_by(SentMessage.status)
            .all()
        )

        # 各Bot消息数
        bot_counts = (
            db.query(SentMessage.bot_id, func.count(SentMessage.id).label("count"))
            .filter(SentMessage.consumer_id == consumer.consumer_id)
            .group_by(SentMessage.bot_id)
            .all()
        )

        # 今日消息数
        from datetime import datetime

        today = datetime.utcnow().date()
        today_messages = (
            db.query(func.count(SentMessage.id))
            .filter(
                and_(
                    SentMessage.consumer_id == consumer.consumer_id,
                    func.date(SentMessage.created_at) == today,
                )
            )
            .scalar()
        )

        # 成功率
        sent_messages = (
            db.query(func.count(SentMessage.id))
            .filter(
                and_(
                    SentMessage.consumer_id == consumer.consumer_id,
                    SentMessage.status == "sent",
                )
            )
            .scalar()
        )

        success_rate = (
            (sent_messages / total_messages * 100) if total_messages > 0 else 0
        )

        return {
            "message": "Message statistics retrieved successfully",
            "data": {
                "total_messages": total_messages,
                "today_messages": today_messages,
                "success_rate": round(success_rate, 2),
                "status_breakdown": {status: count for status, count in status_counts},
                "bot_breakdown": {bot_id: count for bot_id, count in bot_counts},
            },
        }

    except Exception as e:
        logger.error(f"Get message stats error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve message statistics",
        )
