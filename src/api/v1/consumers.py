"""
Consumer Management API v1
"""

import logging
import os
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import and_
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.registry import ConsumerRegistry
from ...core.security import SecurityManager
from ...models.consumer import Consumer

router = APIRouter()
security = HTTPBearer()
logger = logging.getLogger(__name__)


# H05 安全修复：请求体使用 Pydantic 模型替代 raw dict
class ConsumerRegisterRequest(BaseModel):
    """消费端注册请求模型"""

    name: str = Field(..., description="消费端名称")
    type: str = Field(..., description="消费端类型")
    owner_name: str = Field(..., description="负责人姓名")
    owner_email: str = Field(..., description="负责人邮箱")
    description: Optional[str] = Field(None, description="描述")
    webhook_url: Optional[str] = Field(None, description="Webhook URL")
    permissions: Optional[List[str]] = Field(default=None, description="权限列表")
    rate_limit: Optional[int] = Field(default=None, description="速率限制")


class ConsumerUpdateRequest(BaseModel):
    """消费端更新请求模型"""

    name: Optional[str] = None
    description: Optional[str] = None
    webhook_url: Optional[str] = None
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None


class ValidateAccessRequest(BaseModel):
    """访问权限验证请求模型"""

    bot_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="目标 Bot ID",
    )
    permission: Optional[str] = Field(
        None,
        max_length=128,
        description="要验证的权限名称",
    )


async def get_current_consumer(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> Consumer:
    """获取当前消费端"""
    try:
        # 解析JWT令牌
        security_manager = SecurityManager(db)
        payload = security_manager.verify_jwt_token(credentials.credentials)

        if not payload:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
            )

        consumer_id = payload.get("consumer_id")
        registry = ConsumerRegistry(db, security_manager)
        consumer = registry.get_consumer(consumer_id)

        if not consumer:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Consumer not found"
            )

        return consumer
    except Exception as e:
        logger.error(f"Authentication error: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication failed"
        )


@router.post("/register", response_model=dict, status_code=status.HTTP_201_CREATED)
async def register_consumer(
    consumer_data: ConsumerRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
):
    """注册新的消费端

    需要运维授权（X-Admin-Token 与 .env 的 ADMIN_TOKEN 比对）：
    注册接口返回一次性明文凭证，开放注册等于任何人可自造 consumer。
    agent 侧引导脚本 agent/bootstrap.sh 是预期调用方。
    """
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin token not configured; registration disabled",
        )
    if x_admin_token != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin token"
        )
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))

        # H05: Pydantic 已自动校验必填字段，无需手动检查

        # 注册消费端
        consumer = registry.register_consumer(
            name=consumer_data.name,
            consumer_type=consumer_data.type,
            owner_name=consumer_data.owner_name,
            owner_email=consumer_data.owner_email,
            description=consumer_data.description,
            webhook_url=consumer_data.webhook_url,
            permissions=consumer_data.permissions,
            rate_limit=consumer_data.rate_limit,
            created_by="system",
        )

        # 记录审计日志
        client_ip = request.client.host
        registry._log_audit_event(
            consumer_id=consumer.consumer_id,
            action="api_consumer_registered",
            resource_type="consumer",
            resource_id=consumer.consumer_id,
            ip_address=client_ip,
            details={"registration_method": "api"},
        )

        return {
            "message": "Consumer registered successfully",
            "consumer_id": consumer.consumer_id,
            "api_key": consumer.api_key,
            "api_secret": consumer._plain_api_secret,  # C03: 仅注册时返回一次明文
        }

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Consumer registration error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration failed",
        )


@router.get("/me", response_model=dict)
async def get_consumer_info(current_consumer: Consumer = Depends(get_current_consumer)):
    """获取当前消费端信息"""
    try:
        # 移除敏感信息
        consumer_info = current_consumer.to_dict()
        consumer_info.pop("api_secret", None)  # 不返回API Secret

        return {
            "message": "Consumer information retrieved successfully",
            "data": consumer_info,
        }
    except Exception as e:
        logger.error(f"Get consumer info error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve consumer information",
        )


@router.put("/me", response_model=dict)
async def update_consumer_info(
    update_data: ConsumerUpdateRequest,
    current_consumer: Consumer = Depends(get_current_consumer),
    db: Session = Depends(get_db),
):
    """更新当前消费端信息"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))

        # H05: Pydantic 模型已限制可更新字段，配合 H03 白名单双重保护
        safe_data = update_data.model_dump(exclude_unset=True)

        updated_consumer = registry.update_consumer(
            current_consumer.consumer_id, **safe_data
        )

        if not updated_consumer:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Consumer not found"
            )

        # 移除敏感信息
        consumer_info = updated_consumer.to_dict()
        consumer_info.pop("api_secret", None)

        return {
            "message": "Consumer information updated successfully",
            "data": consumer_info,
        }

    except Exception as e:
        logger.error(f"Update consumer info error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update consumer information",
        )


@router.get("/stats", response_model=dict)
async def get_consumer_stats(
    current_consumer: Consumer = Depends(get_current_consumer),
    db: Session = Depends(get_db),
):
    """获取消费端统计信息"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))
        stats = registry.get_consumer_stats(current_consumer.consumer_id)

        return {"message": "Statistics retrieved successfully", "data": stats}
    except Exception as e:
        logger.error(f"Get consumer stats error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve statistics",
        )


@router.post("/rotate-keys", response_model=dict)
async def rotate_api_keys(
    current_consumer: Consumer = Depends(get_current_consumer),
    db: Session = Depends(get_db),
):
    """轮换API密钥"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))
        security_manager = SecurityManager(db)

        # 生成新的API密钥
        new_api_key = security_manager.generate_api_key()
        new_api_secret_plain = security_manager.generate_api_secret()

        # C03: 直接更新凭证字段（不走 update_consumer 白名单）
        from src.models.consumer import _hash_secret

        current_consumer.api_key = new_api_key
        current_consumer.api_secret = _hash_secret(new_api_secret_plain)
        db.commit()
        db.refresh(current_consumer)

        # 发送通知
        registry.send_notification(
            consumer_id=current_consumer.consumer_id,
            notification_type="security",
            title="API密钥已轮换",
            content="您的API密钥已安全轮换，请更新您的应用程序配置。",
            severity="warning",
        )

        return {
            "message": "API keys rotated successfully",
            "api_key": new_api_key,
            "api_secret": new_api_secret_plain,  # C03: 仅轮换时返回一次明文
        }

    except Exception as e:
        logger.error(f"Rotate API keys error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to rotate API keys",
        )


@router.get("/notifications", response_model=dict)
async def get_notifications(
    skip: int = 0,
    limit: int = 20,
    status: Optional[str] = None,
    severity: Optional[str] = None,
    current_consumer: Consumer = Depends(get_current_consumer),
    db: Session = Depends(get_db),
):
    """获取通知列表"""
    try:
        from ...models.notification import Notification

        query = db.query(Notification).filter(
            Notification.consumer_id == current_consumer.consumer_id
        )

        if status:
            query = query.filter(Notification.status == status)
        if severity:
            query = query.filter(Notification.severity == severity)

        total = query.count()
        notifications = (
            query.order_by(Notification.created_at.desc())
            .offset(skip)
            .limit(limit)
            .all()
        )

        return {
            "message": "Notifications retrieved successfully",
            "data": {
                "total": total,
                "notifications": [n.to_dict() for n in notifications],
            },
        }

    except Exception as e:
        logger.error(f"Get notifications error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve notifications",
        )


@router.put("/notifications/{notification_id}/read", response_model=dict)
async def mark_notification_as_read(
    notification_id: str,
    current_consumer: Consumer = Depends(get_current_consumer),
    db: Session = Depends(get_db),
):
    """标记通知为已读"""
    try:
        from ...models.notification import Notification

        notification = (
            db.query(Notification)
            .filter(
                and_(
                    Notification.notification_id == notification_id,
                    Notification.consumer_id == current_consumer.consumer_id,
                )
            )
            .first()
        )

        if not notification:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found"
            )

        notification.mark_as_read()
        db.commit()

        return {"message": "Notification marked as read successfully"}

    except Exception as e:
        logger.error(f"Mark notification as read error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to mark notification as read",
        )


@router.post("/validate-access", response_model=dict)
async def validate_access(
    validation_data: ValidateAccessRequest,
    current_consumer: Consumer = Depends(get_current_consumer),
    db: Session = Depends(get_db),
):
    """验证访问权限"""
    try:
        registry = ConsumerRegistry(db, SecurityManager(db))

        # Pydantic 已自动校验 bot_id 必填，无需手动检查
        bot_id = validation_data.bot_id
        permission = validation_data.permission

        # 验证访问权限
        can_access = registry.validate_consumer_access(
            current_consumer, bot_id, permission
        )

        return {
            "message": "Access validation completed",
            "data": {
                "can_access": can_access,
                "consumer_id": current_consumer.consumer_id,
                "bot_id": bot_id,
                "permission": permission,
            },
        }

    except Exception as e:
        logger.error(f"Validate access error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to validate access",
        )
