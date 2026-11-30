from datetime import datetime

from sqlalchemy import Column, DateTime, Index, Integer, String, UniqueConstraint

from src.core.database import Base


class ChatMember(Base):
    """
    群成员信息模型

    记录各个群聊中的成员信息，支持 @ 提及功能和权限控制。
    """

    __tablename__ = "chat_members"

    id = Column(Integer, primary_key=True, index=True)
    chat_id = Column(String(128), index=True, nullable=False, doc="群聊 ID")
    bot_id = Column(
        String(128), index=True, nullable=False, doc="同步此记录的机器人 ID"
    )
    user_id = Column(
        String(128), index=True, nullable=False, doc="用户 open_id 或 union_id"
    )
    name = Column(String(128), nullable=False, doc="用户显示名称")
    tenant_key = Column(String(128), nullable=True, doc="租户标识")
    role = Column(
        String(32), default="member", nullable=False, doc="角色: owner/admin/member"
    )
    joined_at = Column(
        DateTime, default=datetime.utcnow, nullable=False, doc="加入群聊的时间"
    )
    status = Column(
        String(32), default="active", nullable=False, doc="状态: active/left"
    )
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("chat_id", "user_id", name="uix_chat_member_chat_user"),
        Index("idx_chat_members_chat_role", "chat_id", "role"),
    )

    def __repr__(self):
        return f"<ChatMember(chat_id='{self.chat_id}', user_id='{self.user_id}', name='{self.name}', role='{self.role}')>"
