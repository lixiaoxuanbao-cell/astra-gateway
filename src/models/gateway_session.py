"""
GatewaySession 模型

网关级会话模型，用于跨消费者、跨渠道追踪会话状态。
支持 chat_id 自动补全和消费者绑定。
"""

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import (
    Column,
    DateTime,
    Index,
    Integer,
    String,
)
from sqlalchemy.sql import func

from src.core.database import Base


def _safe_isoformat(dt) -> Optional[str]:
    """安全地将 datetime 转为 ISO 格式字符串"""
    return dt.isoformat() if dt else None


class GatewaySession(Base):
    """网关会话模型

    管理机器人与聊天窗口之间的会话状态。
    session_id: gw_sess_{uuid}
    """

    __tablename__ = "gateway_sessions"

    # ---- 主键 ----
    id = Column(Integer, primary_key=True)
    session_id = Column(String(64), unique=True, nullable=False, index=True)

    # ---- 路由绑定 ----
    bot_id = Column(String(64), nullable=False, index=True)
    channel_code = Column(Integer, nullable=False)
    chat_id = Column(String(128), nullable=True, index=True)
    chat_type = Column(String(32), nullable=True)  # p2p / group

    # ---- 消费者绑定 ----
    consumer_id = Column(String(64), nullable=True, index=True)
    consumer_session_id = Column(String(128), nullable=True)

    # ---- 进程绑定 ----
    pid = Column(Integer, nullable=True, index=True)
    process_name = Column(String(64), nullable=True)
    last_heartbeat = Column(DateTime, server_default=func.now(), nullable=True)

    # ---- 状态与周期 ----
    status = Column(String(16), server_default="active", nullable=False, index=True)
    ttl_minutes = Column(Integer, server_default="60", nullable=False)

    # ---- 审计信息 ----
    created_at = Column(DateTime, server_default=func.now(), nullable=True)
    last_active_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=True
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.session_id:
            self.session_id = f"gw_sess_{uuid.uuid4().hex}"  # ✅ 使用完整 UUID
        if not self.created_at:
            self.created_at = datetime.now()
        if not self.last_active_at:
            self.last_active_at = datetime.now()

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "session_id": self.session_id,
            "bot_id": self.bot_id,
            "channel_code": self.channel_code,
            "chat_id": self.chat_id,
            "chat_type": self.chat_type,
            "consumer_id": self.consumer_id,
            "consumer_session_id": self.consumer_session_id,
            "pid": self.pid,
            "process_name": self.process_name,
            "last_heartbeat": _safe_isoformat(self.last_heartbeat),
            "status": self.status,
            "ttl_minutes": self.ttl_minutes,
            "created_at": _safe_isoformat(self.created_at),
            "last_active_at": _safe_isoformat(self.last_active_at),
        }

    def __repr__(self):
        return (
            f"<GatewaySession(session_id='{self.session_id}', bot='{self.bot_id}', "
            f"chat='{self.chat_id}', status='{self.status}')>"
        )


# 定义复合索引
Index("idx_gw_session_bot_chat", GatewaySession.bot_id, GatewaySession.chat_id)
Index(
    "idx_gw_session_consumer_status", GatewaySession.consumer_id, GatewaySession.status
)
Index("idx_gw_sessions_pid", GatewaySession.pid)
