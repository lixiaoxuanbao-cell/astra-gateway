"""
Bot 管理 API v1

提供 Bot 的 CRUD 操作和状态管理。
"""

import logging
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import status as http_status
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ...core.channels import ChannelCode
from ...core.database import get_db
from ...models.bot import Bot, Chat
from ...models.consumer import Consumer

router = APIRouter(prefix="/bots", tags=["bots"])
logger = logging.getLogger(__name__)

# 允许通过 API 更新的字段白名单（防止字段注入）
ALLOWED_UPDATE_FIELDS = {
    "name",
    "description",
    "channel",
    "status",
    "connection_type",
    "direction",
}


# Pydantic 模型
class BotCreate(BaseModel):
    """创建 Bot 请求模型"""

    name: str = Field(..., description="Bot 名称")
    description: Optional[str] = Field(None, description="Bot 描述")
    channel_code: int = Field(..., description="渠道代码")
    app_id: str = Field(..., description="应用 ID")
    app_secret: str = Field(..., description="应用密钥")
    default_chat_id: Optional[str] = Field(None, description="默认聊天 ID")
    owner_consumer_id: Optional[str] = Field(None, description="所属消费者 ID")
    config: Optional[Dict[str, Any]] = Field(
        default_factory=dict, description="Bot 配置"
    )


class BotUpdate(BaseModel):
    """更新 Bot 请求模型"""

    name: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    default_chat_id: Optional[str] = None
    config: Optional[Dict[str, Any]] = None


class BotResponse(BaseModel):
    """Bot 响应模型"""

    bot_id: str
    name: str
    description: Optional[str]
    channel_code: int
    channel_name: str
    app_id: str
    status: str
    is_connected: bool
    last_heartbeat: Optional[datetime]
    supports_text: bool
    supports_card: bool
    supports_image: bool
    supports_file: bool
    supports_audio: bool
    supports_video: bool
    supports_markdown: bool
    total_messages_sent: int
    total_messages_received: int
    total_errors: int
    default_chat_id: Optional[str]
    owner_consumer_id: Optional[str]
    config: Dict[str, Any]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]

    class Config:
        from_attributes = True


# 认证依赖（C02 安全修复：统一使用 src/core/auth.py）
from ...core.auth import verify_admin


# API 端点
@router.post(
    "", response_model=Dict[str, Any], status_code=http_status.HTTP_201_CREATED
)
async def create_bot(
    bot_data: BotCreate,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    创建新的 Bot

    需要管理员权限。
    """
    try:
        # 验证渠道代码
        if not ChannelCode.is_valid(bot_data.channel_code):
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid channel code: {bot_data.channel_code}",
            )

        # 检查 Bot ID 是否已存在
        existing_bot = db.query(Bot).filter(Bot.name == bot_data.name).first()
        if existing_bot:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail=f"Bot with name '{bot_data.name}' already exists",
            )

        # 验证消费者（如果提供）
        if bot_data.owner_consumer_id:
            consumer = (
                db.query(Consumer)
                .filter(Consumer.consumer_id == bot_data.owner_consumer_id)
                .first()
            )
            if not consumer:
                raise HTTPException(
                    status_code=http_status.HTTP_404_NOT_FOUND,
                    detail=f"Consumer not found: {bot_data.owner_consumer_id}",
                )

        # 创建 Bot
        bot = Bot(
            name=bot_data.name,
            description=bot_data.description,
            channel_code=bot_data.channel_code,
            channel_name=ChannelCode.get_channel_name(bot_data.channel_code)
            or "unknown",
            app_id=bot_data.app_id,
            default_chat_id=bot_data.default_chat_id,
            owner_consumer_id=bot_data.owner_consumer_id,
            config=bot_data.config,
            created_by="admin",
        )
        # C07 安全修复：使用加密方法存储 app_secret
        bot.set_app_secret(bot_data.app_secret)

        # 根据渠道设置能力
        if bot_data.channel_code == ChannelCode.FEISHU:
            bot.supports_card = True
            bot.supports_image = True
            bot.supports_file = True
            bot.supports_markdown = True

        db.add(bot)
        db.commit()
        db.refresh(bot)

        logger.info(f"Bot created: {bot.bot_id} ({bot.name})")

        return {"message": "Bot created successfully", "data": bot.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Create bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create bot: {str(e)}",
        )


@router.get("", response_model=Dict[str, Any])
async def list_bots(
    skip: int = Query(0, ge=0, description="跳过记录数"),
    limit: int = Query(100, ge=1, le=1000, description="返回记录数"),
    bot_status: Optional[str] = Query(None, alias="status", description="状态过滤"),
    channel_code: Optional[int] = Query(None, description="渠道代码过滤"),
    search: Optional[str] = Query(None, description="搜索关键词"),
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    列出所有 Bot

    需要管理员权限。支持分页和过滤。
    """
    try:
        query = db.query(Bot)

        # 应用过滤
        if bot_status:
            query = query.filter(Bot.status == bot_status)
        if channel_code:
            query = query.filter(Bot.channel_code == channel_code)
        if search:
            query = query.filter(
                or_(Bot.name.ilike(f"%{search}%"), Bot.description.ilike(f"%{search}%"))
            )

        # 统计总数
        total = query.count()

        # 分页
        bots = query.order_by(Bot.created_at.desc()).offset(skip).limit(limit).all()

        return {
            "message": "Bots listed successfully",
            "data": {
                "bots": [bot.to_dict() for bot in bots],
                "total": total,
                "skip": skip,
                "limit": limit,
            },
        }

    except Exception as e:
        logger.error(f"List bots error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list bots: {str(e)}",
        )


@router.get("/{bot_id}", response_model=Dict[str, Any])
async def get_bot(
    bot_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    获取单个 Bot 详情

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        return {"message": "Bot retrieved successfully", "data": bot.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get bot: {str(e)}",
        )


@router.put("/{bot_id}", response_model=Dict[str, Any])
async def update_bot(
    bot_id: str,
    bot_data: BotUpdate,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    更新 Bot 信息

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        # 更新字段（仅允许白名单内的字段，防止字段注入）
        update_data = bot_data.model_dump(exclude_unset=True)

        for key, value in update_data.items():
            if key in ALLOWED_UPDATE_FIELDS and hasattr(bot, key):
                setattr(bot, key, value)

        db.commit()
        db.refresh(bot)

        logger.info(f"Bot updated: {bot_id}")

        return {"message": "Bot updated successfully", "data": bot.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Update bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update bot: {str(e)}",
        )


@router.post("/{bot_id}/activate", response_model=Dict[str, Any])
async def activate_bot(
    bot_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    激活 Bot

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        bot.activate()
        db.commit()

        logger.info(f"Bot activated: {bot_id}")

        return {"message": "Bot activated successfully", "data": bot.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Activate bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to activate bot: {str(e)}",
        )


@router.post("/{bot_id}/deactivate", response_model=Dict[str, Any])
async def deactivate_bot(
    bot_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    停用 Bot

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        bot.deactivate()
        db.commit()

        logger.info(f"Bot deactivated: {bot_id}")

        return {"message": "Bot deactivated successfully", "data": bot.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Deactivate bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to deactivate bot: {str(e)}",
        )


@router.delete("/{bot_id}", response_model=Dict[str, Any])
async def delete_bot(
    bot_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    删除 Bot

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        bot_name = bot.name
        db.delete(bot)
        db.commit()

        logger.info(f"Bot deleted: {bot_id} ({bot_name})")

        return {"message": "Bot deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Delete bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete bot: {str(e)}",
        )


@router.get("/{bot_id}/stats", response_model=Dict[str, Any])
async def get_bot_stats(
    bot_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    获取 Bot 统计信息

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        # 获取关联的聊天统计
        chat_count = (
            db.query(func.count(Chat.id)).filter(Chat.bot_id == bot_id).scalar()
        )

        active_chat_count = (
            db.query(func.count(Chat.id))
            .filter(and_(Chat.bot_id == bot_id, Chat.is_active.is_(True)))
            .scalar()
        )

        return {
            "message": "Bot stats retrieved successfully",
            "data": {
                "bot_id": bot.bot_id,
                "name": bot.name,
                "total_messages_sent": bot.total_messages_sent,
                "total_messages_received": bot.total_messages_received,
                "total_errors": bot.total_errors,
                "is_connected": bot.is_connected,
                "last_heartbeat": (
                    bot.last_heartbeat.isoformat() if bot.last_heartbeat else None
                ),
                "chat_count": chat_count,
                "active_chat_count": active_chat_count,
                "status": bot.status,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get bot stats error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get bot stats: {str(e)}",
        )


@router.post("/{bot_id}/heartbeat", response_model=Dict[str, Any])
async def bot_heartbeat(
    bot_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    Bot 心跳更新

    需要管理员权限。
    """
    try:
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()

        if not bot:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {bot_id}",
            )

        bot.update_heartbeat()
        bot.is_connected = True
        db.commit()

        return {
            "message": "Heartbeat updated successfully",
            "data": {
                "bot_id": bot.bot_id,
                "last_heartbeat": (
                    bot.last_heartbeat.isoformat() if bot.last_heartbeat else None
                ),
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Bot heartbeat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update heartbeat: {str(e)}",
        )
