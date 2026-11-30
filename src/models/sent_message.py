"""
SentMessage 模型 - 从 consumer.py 拆分（M14）
存储通过 MCP/CLI 发送的消息，不供 RPA 处理
"""

import uuid
from datetime import datetime
from typing import Any, Dict

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from src.core.database import Base


class SentMessage(Base):
    """发送消息模型 - 存储通过 MCP/CLI 发送的消息，不供 RPA 处理"""

    __tablename__ = "sent_messages"

    id = Column(Integer, primary_key=True)
    message_id = Column(String(128), unique=True, nullable=False, index=True)
    consumer_id = Column(
        String(64), ForeignKey("consumers.consumer_id"), nullable=False
    )
    bot_id = Column(String(32), nullable=False, index=True)

    # 消息内容
    message_type = Column(
        String(16), nullable=False
    )  # text, card, image, file, audio, video
    content = Column(JSON, nullable=False)
    raw_content = Column(Text)

    # 发送者信息
    sender_id = Column(String(64))  # 发送者ID（用户或系统）

    # 目标信息
    target_chat_id = Column(String(128))  # 目标聊天ID
    target_thread_id = Column(String(128))  # 目标会话ID
    parent_id = Column(String(128))  # 父消息ID（回复消息时）

    # 发送状态跟踪
    status = Column(String(16), default="pending", index=True)  # pending, sent, failed
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    error_message = Column(Text)

    # 飞书返回信息
    feishu_message_id = Column(String(128))  # 飞书返回的消息ID
    feishu_msg_key = Column(String(128))  # 飞书消息密钥（用于更新卡片）

    # 时间戳
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    sent_at = Column(DateTime(timezone=True))

    # 审计信息
    ip_address = Column(String(45))
    user_agent = Column(Text)
    request_id = Column(String(64))

    # 元数据
    message_metadata = Column(JSON, default={})

    # 关系
    consumer = relationship("Consumer", back_populates="sent_messages")

    # 复合索引
    __table_args__ = (
        Index("idx_sent_message_consumer_status", "consumer_id", "status"),
        Index("idx_sent_message_bot_created", "bot_id", "created_at"),
        Index("idx_sent_message_status_created", "status", "created_at"),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # 发送消息自动生成 msg_ 前缀的 message_id
        if not self.message_id:
            self.message_id = f"msg_{uuid.uuid4().hex[:24]}"

    def mark_as_sent(self, feishu_message_id: str = None, feishu_msg_key: str = None):
        """标记为已发送"""
        self.status = "sent"
        self.sent_at = datetime.utcnow()
        if feishu_message_id:
            self.feishu_message_id = feishu_message_id
        if feishu_msg_key:
            self.feishu_msg_key = feishu_msg_key

    def mark_as_failed(self, error_message: str):
        """标记为失败"""
        self.status = "failed"
        self.error_message = error_message

    def mark_as_skipped(self, reason: str = None):
        """标记为跳过（无目标接收者，未投递）。

        2026-08-24 故障教训：此前该场景被记为 sent + 假 feishu_message_id，
        监控完全失真。skipped 如实表达"未投递且不重试"。
        """
        self.status = "skipped"
        self.feishu_message_id = None
        self.sent_at = None
        if reason:
            self.error_message = reason

    def can_retry(self) -> bool:
        """检查是否可以重试"""
        return self.retry_count < self.max_retries and self.status == "failed"

    def increment_retry(self):
        """增加重试计数"""
        self.retry_count += 1
        if self.retry_count >= self.max_retries:
            self.status = "failed"
        else:
            self.status = "pending"

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "message_id": self.message_id,
            "consumer_id": self.consumer_id,
            "bot_id": self.bot_id,
            "message_type": self.message_type,
            "content": self.content,
            "target_chat_id": self.target_chat_id,
            "target_thread_id": self.target_thread_id,
            "parent_id": self.parent_id,
            "status": self.status,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "error_message": self.error_message,
            "feishu_message_id": self.feishu_message_id,
            "feishu_msg_key": self.feishu_msg_key,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "metadata": self.message_metadata,
        }

    def __repr__(self):
        return f"<SentMessage(id={self.id}, message_id='{self.message_id}', status='{self.status}')>"
