"""
Consumer model for Astra Gateway
"""

import hmac
import secrets
import string
import uuid
from typing import Any, Dict

import bcrypt
from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

# C11 安全修复：统一使用 database.py 中的 Base，避免双重 declarative_base()
from src.core.database import Base

# C10 重构：统一使用 masking 模块进行脱敏
from src.core.masking import mask_api_key


def _hash_secret(plain: str) -> str:
    """C03: bcrypt 哈希（截断 72 字节限制）"""
    password_bytes = plain.encode("utf-8")[:72]
    return bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode("utf-8")


def _verify_secret(plain: str, hashed: str) -> bool:
    """C03: bcrypt 验证"""
    try:
        password_bytes = plain.encode("utf-8")[:72]
        return bcrypt.checkpw(password_bytes, hashed.encode("utf-8"))
    except Exception:
        return False


class Consumer(Base):
    """消费端模型"""

    __tablename__ = "consumers"

    id = Column(Integer, primary_key=True)
    consumer_id = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    description = Column(Text)
    type = Column(
        String(32), nullable=False, index=True
    )  # skill_radar, news_radar, etc.
    status = Column(
        String(16), default="active", index=True
    )  # active, inactive, suspended
    is_default = Column(Boolean, server_default="false", nullable=False, index=True)
    can_capture_session = Column(
        Boolean, server_default="false", nullable=False, index=True
    )  # AI session 自动捕获

    # 认证信息
    api_key = Column(String(128), unique=True, nullable=False, index=True)
    api_secret = Column(String(256), nullable=False)
    webhook_url = Column(Text)

    # 联系信息
    owner_name = Column(String(64))
    owner_email = Column(String(128))
    contact_info = Column(JSON)  # 其他联系信息

    # 权限配置
    # DEPRECATED: 使用 consumer_bot_bindings 表替代，将在后续版本移除
    permissions = Column(JSON, default=[])  # 权限列表
    rate_limit = Column(Integer, default=100)  # 每分钟请求限制

    # 审计信息
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_accessed_at = Column(DateTime(timezone=True))
    created_by = Column(String(64))

    # 元数据
    consumer_metadata = Column(JSON, default={})

    # 关系
    received_messages = relationship("ReceivedMessage", back_populates="consumer")
    sent_messages = relationship("SentMessage", back_populates="consumer")
    notifications = relationship("Notification", back_populates="consumer")
    audit_logs = relationship("AuditLog", back_populates="consumer")

    def __init__(self, **kwargs):
        # C03 安全修复：_plain_api_secret 仅在注册时临时持有明文，不存数据库
        self._plain_api_secret = None
        super().__init__(**kwargs)
        if not self.consumer_id:
            self.consumer_id = self.generate_consumer_id()
        if not self.api_key:
            self.api_key = self.generate_api_key()
        if not self.api_secret:
            plain_secret = self.generate_api_secret()
            self._plain_api_secret = plain_secret
            self.api_secret = _hash_secret(plain_secret)

    @staticmethod
    def generate_consumer_id() -> str:
        """生成消费端ID"""
        return f"cons_{uuid.uuid4().hex[:16]}"

    @staticmethod
    def generate_api_key() -> str:
        """生成API Key"""
        prefix = "fg_"
        key_part = "".join(
            secrets.choice(string.ascii_letters + string.digits) for _ in range(32)
        )
        return f"{prefix}{key_part}"

    @staticmethod
    def generate_api_secret() -> str:
        """生成API Secret"""
        return secrets.token_urlsafe(64)

    def verify_api_key(self, api_key: str) -> bool:
        """验证API Key"""
        return hmac.compare_digest(self.api_key, api_key)

    def verify_api_secret(self, api_secret: str) -> bool:
        """验证API Secret（C03 安全修复：使用 bcrypt 验证）"""
        return _verify_secret(api_secret, self.api_secret)

    def generate_signature(self, data: str, timestamp: str) -> str:
        """生成签名（注意：哈希存储后此方法已不可用，保留兼容性）"""
        raise NotImplementedError(
            "generate_signature is deprecated after C03 fix. "
            "API Secret is now stored as bcrypt hash and cannot be used for HMAC signing."
        )

    def verify_signature(self, data: str, timestamp: str, signature: str) -> bool:
        """验证签名（注意：哈希存储后此方法已不可用，保留兼容性）"""
        raise NotImplementedError(
            "verify_signature is deprecated after C03 fix. "
            "API Secret is now stored as bcrypt hash and cannot be used for HMAC signing."
        )

    def has_permission(self, permission: str) -> bool:
        """检查权限"""
        return permission in self.permissions

    def update_last_accessed(self):
        """更新最后访问时间"""
        self.last_accessed_at = func.now()

    def suspend(self):
        """暂停消费端"""
        self.status = "suspended"

    def activate(self):
        """激活消费端"""
        self.status = "active"

    def deactivate(self):
        """停用消费端"""
        self.status = "inactive"

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典（H02 安全修复：api_key 默认脱敏）"""
        return {
            "consumer_id": self.consumer_id,
            "name": self.name,
            "description": self.description,
            "type": self.type,
            "status": self.status,
            "api_key": mask_api_key(self.api_key) if self.api_key else None,
            "webhook_url": self.webhook_url,
            "owner_name": self.owner_name,
            "owner_email": self.owner_email,
            "permissions": self.permissions,
            "rate_limit": self.rate_limit,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "last_accessed_at": (
                self.last_accessed_at.isoformat() if self.last_accessed_at else None
            ),
            "metadata": self.consumer_metadata,
        }

    def __repr__(self):
        return f"<Consumer(id={self.id}, name='{self.name}', type='{self.type}', status='{self.status}')>"
