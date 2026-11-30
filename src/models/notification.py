"""
Notification 模型 - 从 consumer.py 拆分（M14）
通知管理
"""

import uuid
from datetime import datetime
from typing import Any, Dict

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from src.core.database import Base


class Notification(Base):
    """通知模型"""

    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True)
    notification_id = Column(String(64), unique=True, nullable=False)
    consumer_id = Column(
        String(64), ForeignKey("consumers.consumer_id"), nullable=False
    )

    # 通知内容
    notification_type = Column(
        String(32), nullable=False
    )  # api_change, security_alert, etc.
    title = Column(String(256), nullable=False)
    content = Column(Text, nullable=False)
    severity = Column(String(16), default="info")  # info, warning, error, critical

    # 发送状态
    status = Column(String(16), default="pending")  # pending, sent, failed, read
    sent_at = Column(DateTime(timezone=True))
    read_at = Column(DateTime(timezone=True))

    # 通知方式
    email_sent = Column(Boolean, default=False)
    webhook_sent = Column(Boolean, default=False)
    in_app_sent = Column(Boolean, default=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # 关系
    consumer = relationship("Consumer", back_populates="notifications")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.notification_id:
            self.notification_id = f"notif_{uuid.uuid4().hex}"

    def mark_as_sent(self):
        """标记为已发送"""
        self.status = "sent"
        self.sent_at = datetime.utcnow()

    def mark_as_read(self):
        """标记为已读"""
        self.status = "read"
        self.read_at = datetime.utcnow()

    def mark_as_failed(self):
        """标记为失败"""
        self.status = "failed"

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "notification_id": self.notification_id,
            "consumer_id": self.consumer_id,
            "notification_type": self.notification_type,
            "title": self.title,
            "content": self.content,
            "severity": self.severity,
            "status": self.status,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "read_at": self.read_at.isoformat() if self.read_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<Notification(id={self.id}, notification_id='{self.notification_id}', severity='{self.severity}')>"
