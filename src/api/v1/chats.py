"""
Chat 管理 API v1

提供 Chat 的 CRUD 操作和状态管理。
"""

import logging
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ...core.channels import ChannelCode
from ...core.database import get_db
from ...models.bot import Bot, Chat

router = APIRouter(prefix="/chats", tags=["chats"])
logger = logging.getLogger(__name__)


# Pydantic 模型
class ChatCreate(BaseModel):
    """创建 Chat 请求模型"""

    name: str = Field(..., description="聊天名称")
    description: Optional[str] = Field(None, description="聊天描述")
    bot_id: str = Field(..., description="关联的 Bot ID")
    channel_code: int = Field(..., description="渠道代码")
    chat_type: str = Field(
        default="group", description="聊天类型: private, group, channel"
    )
    config: Optional[Dict[str, Any]] = Field(
        default_factory=dict, description="聊天配置"
    )


class ChatUpdate(BaseModel):
    """更新 Chat 请求模型"""

    name: Optional[str] = None
    description: Optional[str] = None
    chat_type: Optional[str] = None
    is_active: Optional[bool] = None
    config: Optional[Dict[str, Any]] = None


class ChatResponse(BaseModel):
    """Chat 响应模型"""

    chat_id: str
    name: Optional[str]
    description: Optional[str]
    bot_id: str
    channel_code: int
    chat_type: str
    is_active: bool
    config: Dict[str, Any]
    total_messages: int
    last_message_at: Optional[datetime]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]

    class Config:
        from_attributes = True


# 认证依赖（C02 安全修复：统一使用 src/core/auth.py）
from ...core.auth import verify_admin


# API 端点
@router.post("", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def create_chat(
    chat_data: ChatCreate,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    创建新的 Chat

    需要管理员权限。
    """
    try:
        # 验证渠道代码
        if not ChannelCode.is_valid(chat_data.channel_code):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid channel code: {chat_data.channel_code}",
            )

        # 验证聊天类型
        if chat_data.chat_type not in ["private", "group", "channel"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid chat type: {chat_data.chat_type}",
            )

        # 验证 Bot 是否存在
        bot = db.query(Bot).filter(Bot.bot_id == chat_data.bot_id).first()
        if not bot:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Bot not found: {chat_data.bot_id}",
            )

        # 创建 Chat
        chat = Chat(
            name=chat_data.name,
            description=chat_data.description,
            bot_id=chat_data.bot_id,
            channel_code=chat_data.channel_code,
            chat_type=chat_data.chat_type,
            config=chat_data.config,
            created_by="admin",
        )

        db.add(chat)
        db.commit()
        db.refresh(chat)

        logger.info(f"Chat created: {chat.chat_id} ({chat.name})")

        return {"message": "Chat created successfully", "data": chat.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Create chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create chat: {str(e)}",
        )


@router.get("", response_model=Dict[str, Any])
async def list_chats(
    skip: int = Query(0, ge=0, description="跳过记录数"),
    limit: int = Query(100, ge=1, le=1000, description="返回记录数"),
    bot_id: Optional[str] = Query(None, description="Bot ID 过滤"),
    channel_code: Optional[int] = Query(None, description="渠道代码过滤"),
    chat_type: Optional[str] = Query(None, description="聊天类型过滤"),
    is_active: Optional[bool] = Query(None, description="是否激活过滤"),
    search: Optional[str] = Query(None, description="搜索关键词"),
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    列出所有 Chat

    需要管理员权限。支持分页和过滤。
    """
    try:
        query = db.query(Chat)

        # 应用过滤
        if bot_id:
            query = query.filter(Chat.bot_id == bot_id)
        if channel_code:
            query = query.filter(Chat.channel_code == channel_code)
        if chat_type:
            query = query.filter(Chat.chat_type == chat_type)
        if is_active is not None:
            query = query.filter(Chat.is_active == is_active)
        if search:
            query = query.filter(
                or_(
                    Chat.name.ilike(f"%{search}%"),
                    Chat.description.ilike(f"%{search}%"),
                )
            )

        # 统计总数
        total = query.count()

        # 分页
        chats = query.order_by(Chat.created_at.desc()).offset(skip).limit(limit).all()

        return {
            "message": "Chats listed successfully",
            "data": {
                "chats": [chat.to_dict() for chat in chats],
                "total": total,
                "skip": skip,
                "limit": limit,
            },
        }

    except Exception as e:
        logger.error(f"List chats error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list chats: {str(e)}",
        )


@router.get("/{chat_id}", response_model=Dict[str, Any])
async def get_chat(
    chat_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    获取单个 Chat 详情

    需要管理员权限。
    """
    try:
        chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()

        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat not found: {chat_id}",
            )

        return {"message": "Chat retrieved successfully", "data": chat.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get chat: {str(e)}",
        )


@router.put("/{chat_id}", response_model=Dict[str, Any])
async def update_chat(
    chat_id: str,
    chat_data: ChatUpdate,
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    更新 Chat 信息

    需要管理员权限。
    """
    try:
        chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()

        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat not found: {chat_id}",
            )

        # 验证聊天类型（如果提供）
        if chat_data.chat_type and chat_data.chat_type not in [
            "private",
            "group",
            "channel",
        ]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid chat type: {chat_data.chat_type}",
            )

        # 更新字段
        update_data = chat_data.model_dump(exclude_unset=True)

        for key, value in update_data.items():
            if hasattr(chat, key):
                setattr(chat, key, value)

        db.commit()
        db.refresh(chat)

        logger.info(f"Chat updated: {chat_id}")

        return {"message": "Chat updated successfully", "data": chat.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Update chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update chat: {str(e)}",
        )


@router.post("/{chat_id}/activate", response_model=Dict[str, Any])
async def activate_chat(
    chat_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    激活 Chat

    需要管理员权限。
    """
    try:
        chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()

        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat not found: {chat_id}",
            )

        chat.activate()
        db.commit()

        logger.info(f"Chat activated: {chat_id}")

        return {"message": "Chat activated successfully", "data": chat.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Activate chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to activate chat: {str(e)}",
        )


@router.post("/{chat_id}/deactivate", response_model=Dict[str, Any])
async def deactivate_chat(
    chat_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    停用 Chat

    需要管理员权限。
    """
    try:
        chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()

        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat not found: {chat_id}",
            )

        chat.deactivate()
        db.commit()

        logger.info(f"Chat deactivated: {chat_id}")

        return {"message": "Chat deactivated successfully", "data": chat.to_dict()}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Deactivate chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to deactivate chat: {str(e)}",
        )


@router.delete("/{chat_id}", response_model=Dict[str, Any])
async def delete_chat(
    chat_id: str, admin: bool = Depends(verify_admin), db: Session = Depends(get_db)
):
    """
    删除 Chat

    需要管理员权限。
    """
    try:
        chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()

        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat not found: {chat_id}",
            )

        chat_name = chat.name
        db.delete(chat)
        db.commit()

        logger.info(f"Chat deleted: {chat_id} ({chat_name})")

        return {"message": "Chat deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Delete chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete chat: {str(e)}",
        )


@router.get("/bot/{bot_id}", response_model=Dict[str, Any])
async def list_chats_by_bot(
    bot_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    is_active: Optional[bool] = Query(None, description="是否激活过滤"),
    admin: bool = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """
    列出指定 Bot 的所有 Chat

    需要管理员权限。
    """
    try:
        # 验证 Bot 是否存在
        bot = db.query(Bot).filter(Bot.bot_id == bot_id).first()
        if not bot:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Bot not found: {bot_id}"
            )

        query = db.query(Chat).filter(Chat.bot_id == bot_id)

        if is_active is not None:
            query = query.filter(Chat.is_active == is_active)

        # 统计总数
        total = query.count()

        # 分页
        chats = query.order_by(Chat.created_at.desc()).offset(skip).limit(limit).all()

        return {
            "message": "Chats listed successfully",
            "data": {
                "bot_id": bot_id,
                "bot_name": bot.name,
                "chats": [chat.to_dict() for chat in chats],
                "total": total,
                "skip": skip,
                "limit": limit,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"List chats by bot error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list chats: {str(e)}",
        )
