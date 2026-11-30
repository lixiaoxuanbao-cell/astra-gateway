"""
ReceivedMessage 模型 - 从 consumer.py 拆分（M14）
存储从飞书接收的用户消息，供 RPA 处理
"""

from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from src.core.database import Base


class ReceivedMessage(Base):
    """接收消息模型 - 存储从飞书接收的用户消息，供 RPA 处理"""

    __tablename__ = "received_messages"

    id = Column(Integer, primary_key=True)
    message_id = Column(String(128), unique=True, nullable=False)
    consumer_id = Column(
        String(64), ForeignKey("consumers.consumer_id"), nullable=False
    )
    bot_id = Column(String(32), nullable=False, index=True)

    # 消息内容
    message_type = Column(String(16), nullable=False)  # text, card, file
    content = Column(JSON, nullable=False)
    raw_content = Column(Text)

    # 发送信息
    sender_id = Column(String(64))
    chat_id = Column(String(128))
    thread_id = Column(String(128))

    # 状态跟踪
    status = Column(
        String(16), default="pending", index=True
    )  # pending, sent, failed, retrying, completed
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    error_message = Column(Text)

    # 时间戳
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    sent_at = Column(DateTime(timezone=True))
    delivered_at = Column(DateTime(timezone=True))

    # 审计信息
    ip_address = Column(String(45))  # 支持IPv6
    user_agent = Column(Text)
    request_id = Column(String(64))

    # 附件信息
    has_attachments = Column(
        Boolean, nullable=True, default=False, index=True
    )  # 是否有附件
    attachments = Column(
        JSON, nullable=True, default=list
    )  # 附件列表: [{"file_key": "...", "file_type": "...", "filename": "...", "local_path": "..."}]

    # 路由信息扩展 (Batch 1)
    parent_id = Column(String(128), default="")  # 被回复的原消息 ID
    chat_type = Column(String(32), default="")  # p2p / group
    sender_name = Column(String(128), default="")  # 发送者名称
    channel_code = Column(Integer, nullable=True)  # 渠道代码
    session_id = Column(String(128), nullable=True, index=True)  # 网关会话 ID

    # 关系
    consumer = relationship("Consumer", back_populates="received_messages")

    # 复合索引
    __table_args__ = (
        Index("idx_received_message_consumer_status", "consumer_id", "status"),
        Index("idx_received_message_bot_created", "bot_id", "created_at"),
        Index("idx_received_message_status_created", "status", "created_at"),
        Index("idx_received_message_has_attachments", "has_attachments"),  # 附件索引
        Index("idx_received_message_session", "session_id"),  # 会话索引
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # 接收消息使用飞书的 message_id，不生成新的

    def mark_as_sent(self):
        """标记为已发送"""
        self.status = "sent"
        self.sent_at = datetime.utcnow()

    def mark_as_delivered(self):
        """标记为已送达"""
        self.status = "delivered"
        self.delivered_at = datetime.utcnow()

    def mark_as_failed(self, error_message: str):
        """标记为失败"""
        self.status = "failed"
        self.error_message = error_message

    def can_retry(self) -> bool:
        """检查是否可以重试"""
        return self.retry_count < self.max_retries and self.status in [
            "failed",
            "retrying",
        ]

    def increment_retry(self):
        """增加重试计数"""
        self.retry_count += 1
        if self.retry_count >= self.max_retries:
            self.status = "failed"
        else:
            self.status = "retrying"

    def add_attachment(
        self, file_key: str, file_type: str, filename: str, local_path: str
    ) -> None:
        """添加单个附件

        Args:
            file_key: 文件唯一标识
            file_type: 文件类型 (image, file, video, audio 等)
            filename: 文件名
            local_path: 本地存储路径
        """
        current = self.attachments or []
        new_attachment = {
            "file_key": file_key,
            "file_type": file_type,
            "filename": filename,
            "local_path": local_path,
        }
        # 不可变赋值，确保 SQLAlchemy 能检测到 JSON 字段变更
        self.attachments = [*current, new_attachment]
        self.has_attachments = True

    def get_attachments_by_type(self, file_type: str) -> List[Dict[str, Any]]:
        """按类型获取附件

        Args:
            file_type: 文件类型筛选条件

        Returns:
            匹配类型的附件列表
        """
        if not self.attachments:
            return []

        return [att for att in self.attachments if att.get("file_type") == file_type]

    def has_attachment_type(self, file_type: str) -> bool:
        """检查是否存在某类型附件

        Args:
            file_type: 文件类型

        Returns:
            是否存在该类型的附件
        """
        if not self.attachments:
            return False

        return any(att.get("file_type") == file_type for att in self.attachments)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "message_id": self.message_id,
            "consumer_id": self.consumer_id,
            "bot_id": self.bot_id,
            "message_type": self.message_type,
            "content": self.content,
            "status": self.status,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "delivered_at": (
                self.delivered_at.isoformat() if self.delivered_at else None
            ),
            "has_attachments": self.has_attachments,
            "attachments": self.attachments,
            "parent_id": self.parent_id,
            "chat_type": self.chat_type,
            "sender_name": self.sender_name,
            "channel_code": self.channel_code,
            "session_id": self.session_id,
        }

    def __repr__(self):
        return f"<ReceivedMessage(id={self.id}, message_id='{self.message_id}', status='{self.status}')>"
