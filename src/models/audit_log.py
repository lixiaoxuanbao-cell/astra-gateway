"""
AuditLog 模型 - 从 consumer.py 拆分（M14）
审计日志记录
"""

import uuid
from typing import Any, Dict

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from src.core.database import Base


class AuditLog(Base):
    """审计日志模型"""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True)
    log_id = Column(String(64), unique=True, nullable=False)
    consumer_id = Column(String(64), ForeignKey("consumers.consumer_id"))
    action = Column(String(64), nullable=False)
    resource_type = Column(String(32))
    resource_id = Column(String(128))

    # 操作详情
    action_details = Column(JSON)
    old_values = Column(JSON)
    new_values = Column(JSON)

    # 上下文信息
    ip_address = Column(String(45))
    user_agent = Column(Text)
    request_id = Column(String(64))
    session_id = Column(String(128))

    # 结果信息
    status = Column(String(16), default="success")  # success, failed
    error_message = Column(Text)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # 关系
    consumer = relationship("Consumer", back_populates="audit_logs")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.log_id:
            self.log_id = f"audit_{uuid.uuid4().hex}"

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "log_id": self.log_id,
            "consumer_id": self.consumer_id,
            "action": self.action,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "action_details": self.action_details,
            "old_values": self.old_values,
            "new_values": self.new_values,
            "ip_address": self.ip_address,
            "user_agent": self.user_agent,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "status": self.status,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<AuditLog(id={self.id}, log_id='{self.log_id}', action='{self.action}', status='{self.status}')>"
