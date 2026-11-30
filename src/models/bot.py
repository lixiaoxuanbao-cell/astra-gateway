"""
Bot 和 Chat ORM 模型

对齐 DB 实际 schema（2026-03-22 排查确认）。
- Bot: bots 表，32 字段（注册必填7 + 注册可选8 + 能力声明7 + 业务统计7 + 审计3）
- Chat: chats 表，14 字段
"""

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from src.core.crypto import decrypt_value, encrypt_value
from src.core.database import Base

logger = logging.getLogger(__name__)


def _safe_isoformat(dt) -> Optional[str]:
    """安全地将 datetime 转为 ISO 格式字符串"""
    return dt.isoformat() if dt else None


# ---------------------------------------------------------------------------
# Bot 模型
# ---------------------------------------------------------------------------


class Bot(Base):
    """Bot 模型 — 对齐 bots 表实际 schema"""

    __tablename__ = "bots"

    # ---- 主键 ----
    id = Column(Integer, primary_key=True)
    bot_id = Column(String(64), unique=True, nullable=False, index=True)

    # ---- ① 注册必填字段 ----
    name = Column(String(128), nullable=False)
    app_id = Column(String(128), nullable=False)
    app_secret_encrypted = Column(String(512), nullable=True)
    channel_code = Column(Integer, nullable=False)
    channel_name = Column(String(32), nullable=False)
    status = Column(String(16), server_default="active", nullable=True, index=True)

    # ---- ② 注册可选字段 ----
    description = Column(Text, nullable=True)
    connection_type = Column(String(32), server_default="websocket", nullable=False)
    direction = Column(
        String(32), server_default="receive", nullable=False
    )  # receive / both
    default_chat_id = Column(String(128), nullable=True)
    owner_consumer_id = Column(String(64), nullable=True, index=True)  # 双向通讯时必填
    config = Column(JSONB(astext_type=Text()), server_default="{}", nullable=True)
    created_by = Column(String(64), nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=True)

    # ---- ③ 能力声明字段 ----
    supports_text = Column(Boolean, server_default="true", nullable=True)
    supports_card = Column(Boolean, server_default="false", nullable=True)
    supports_image = Column(Boolean, server_default="false", nullable=True)
    supports_file = Column(Boolean, server_default="false", nullable=True)
    supports_audio = Column(Boolean, server_default="false", nullable=True)
    supports_video = Column(Boolean, server_default="false", nullable=True)
    supports_markdown = Column(Boolean, server_default="false", nullable=True)

    # ---- ④ 业务统计字段（系统自动更新） ----
    is_connected = Column(Boolean, server_default="false", nullable=True)
    last_heartbeat = Column(DateTime, nullable=True)
    total_messages_sent = Column(Integer, server_default="0", nullable=True)
    total_messages_received = Column(Integer, server_default="0", nullable=True)
    total_errors = Column(Integer, server_default="0", nullable=True)
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=True
    )
    last_used_at = Column(DateTime, nullable=True)

    # ---- 构造 ----

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.bot_id:
            self.bot_id = f"bot_{uuid.uuid4().hex[:16]}"

    # ---- 加解密 ----

    def set_app_secret(self, plain_secret: str) -> None:
        """通过 crypto 模块加密存储 app_secret"""
        self.app_secret_encrypted = encrypt_value(plain_secret)

    def get_app_secret(self) -> str:
        """通过 crypto 模块解密读取 app_secret"""
        if not self.app_secret_encrypted:
            return ""
        return decrypt_value(self.app_secret_encrypted)

    # ---- 状态管理 ----

    def activate(self) -> None:
        """激活 Bot"""
        self.status = "active"

    def deactivate(self) -> None:
        """停用 Bot"""
        self.status = "inactive"

    def update_heartbeat(self) -> None:
        """更新心跳时间"""
        self.last_heartbeat = datetime.now()
        self.is_connected = True

    # ---- 序列化 ----

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典（隐藏敏感信息）"""
        return {
            "bot_id": self.bot_id,
            "name": self.name,
            "description": self.description,
            "channel_code": self.channel_code,
            "channel_name": self.channel_name,
            "app_id": self.app_id,
            "status": self.status,
            "connection_type": self.connection_type,
            "direction": self.direction,
            "default_chat_id": self.default_chat_id,
            "owner_consumer_id": self.owner_consumer_id,
            "config": self.config,
            "is_connected": self.is_connected,
            "last_heartbeat": _safe_isoformat(self.last_heartbeat),
            "supports_text": self.supports_text,
            "supports_card": self.supports_card,
            "supports_image": self.supports_image,
            "supports_file": self.supports_file,
            "supports_audio": self.supports_audio,
            "supports_video": self.supports_video,
            "supports_markdown": self.supports_markdown,
            "total_messages_sent": self.total_messages_sent,
            "total_messages_received": self.total_messages_received,
            "total_errors": self.total_errors,
            "created_at": _safe_isoformat(self.created_at),
            "updated_at": _safe_isoformat(self.updated_at),
            "last_used_at": _safe_isoformat(self.last_used_at),
            "created_by": self.created_by,
        }

    def __repr__(self):
        return (
            f"<Bot(id={self.id}, bot_id='{self.bot_id}', "
            f"name='{self.name}', channel_code={self.channel_code}, "
            f"status='{self.status}')>"
        )


# ---------------------------------------------------------------------------
# Chat 模型
# ---------------------------------------------------------------------------


class Chat(Base):
    """Chat 模型 — 对齐 chats 表实际 schema"""

    __tablename__ = "chats"

    # ---- 主键 ----
    id = Column(Integer, primary_key=True)
    chat_id = Column(String(128), unique=True, nullable=False, index=True)

    # ---- 基本信息 ----
    name = Column(String(256), nullable=True)
    description = Column(Text, nullable=True)
    bot_id = Column(String(64), nullable=False, index=True)
    channel_code = Column(Integer, nullable=False)
    chat_type = Column(String(32), server_default="group", nullable=True)
    is_active = Column(Boolean, server_default="true", nullable=True, index=True)
    config = Column(JSONB(astext_type=Text()), server_default="{}", nullable=True)

    # ---- 统计 ----
    total_messages = Column(Integer, server_default="0", nullable=True)
    last_message_at = Column(DateTime, nullable=True)

    # ---- 审计 ----
    created_at = Column(DateTime, server_default=func.now(), nullable=True)
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=True
    )
    created_by = Column(String(64), nullable=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.chat_id:
            self.chat_id = f"chat_{uuid.uuid4().hex[:16]}"

    # ---- 状态管理 ----

    def activate(self) -> None:
        """激活 Chat"""
        self.is_active = True

    def deactivate(self) -> None:
        """停用 Chat"""
        self.is_active = False

    # ---- 序列化 ----

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "chat_id": self.chat_id,
            "name": self.name,
            "description": self.description,
            "bot_id": self.bot_id,
            "channel_code": self.channel_code,
            "chat_type": self.chat_type,
            "is_active": self.is_active,
            "config": self.config,
            "total_messages": self.total_messages,
            "last_message_at": _safe_isoformat(self.last_message_at),
            "created_at": _safe_isoformat(self.created_at),
            "updated_at": _safe_isoformat(self.updated_at),
            "created_by": self.created_by,
        }

    def __repr__(self):
        return (
            f"<Chat(id={self.id}, chat_id='{self.chat_id}', "
            f"name='{self.name}', bot_id='{self.bot_id}', "
            f"type='{self.chat_type}')>"
        )
