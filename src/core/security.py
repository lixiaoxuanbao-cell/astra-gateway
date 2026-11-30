"""
Security Manager for Astra Gateway (Facade)
Delegates to specialised sub-modules while preserving the original public API.
"""

import hashlib
import html
import logging
import secrets
from typing import Any, Dict, Optional

import bcrypt
import redis
from sqlalchemy.orm import Session

from ..models.audit_log import AuditLog
from ..models.consumer import Consumer
from .anomaly_detector import AnomalyDetector
from .jwt_manager import JWTManager
from .rate_limiter import RateLimiter

logger = logging.getLogger(__name__)


class SecurityManager:
    """安全管理器 — Facade，委托给 RateLimiter / JWTManager / AnomalyDetector"""

    def __init__(self, db_session: Session, redis_client: Optional[redis.Redis] = None):
        self.db = db_session
        self.redis = redis_client

        # 速率限制配置（保留属性供 check_rate_limit 查 consumer）
        self.rate_limit_window = 60
        self.default_rate_limit = 100

        # --- 委托对象 ---
        self._rate_limiter = RateLimiter(
            redis_client=redis_client,
            window_seconds=self.rate_limit_window,
            default_limit=self.default_rate_limit,
        )
        self._jwt = JWTManager()
        self._anomaly = AnomalyDetector(
            redis_client=redis_client,
            default_rate_limit=self.default_rate_limit,
        )

    # ------------------------------------------------------------------
    # API 认证 & 签名（保留在 Facade，依赖 db_session）
    # ------------------------------------------------------------------

    def verify_api_credentials(
        self, api_key: str, api_secret: str
    ) -> Optional[Consumer]:
        """验证API凭据"""
        try:
            consumer = (
                self.db.query(Consumer)
                .filter(Consumer.api_key == api_key, Consumer.status == "active")
                .first()
            )

            if not consumer:
                self._log_security_event(
                    action="api_auth_failed",
                    details={"reason": "invalid_api_key_or_inactive"},
                    api_key=api_key,
                )
                return None

            if not consumer.verify_api_secret(api_secret):
                self._log_security_event(
                    action="api_auth_failed",
                    details={"reason": "invalid_api_secret"},
                    api_key=api_key,
                    consumer_id=consumer.consumer_id,
                )
                return None

            self._log_security_event(
                action="api_auth_success",
                consumer_id=consumer.consumer_id,
                api_key=api_key,
            )
            return consumer

        except Exception as e:
            logger.error(f"API authentication error: {e}")
            return None

    def verify_signature(
        self, api_key: str, data: str, timestamp: str, signature: str
    ) -> bool:
        """验证请求签名"""
        try:
            consumer = (
                self.db.query(Consumer).filter(Consumer.api_key == api_key).first()
            )
            if not consumer:
                return False
            return consumer.verify_signature(data, timestamp, signature)
        except Exception as e:
            logger.error(f"Signature verification error: {e}")
            return False

    # ------------------------------------------------------------------
    # 速率限制 — 委托给 RateLimiter
    # ------------------------------------------------------------------

    def check_rate_limit(self, consumer_id: str, api_key: str) -> bool:
        """检查速率限制"""
        try:
            consumer = (
                self.db.query(Consumer)
                .filter(Consumer.consumer_id == consumer_id)
                .first()
            )
            if not consumer:
                return False

            rate_limit = consumer.rate_limit or self.default_rate_limit
            allowed = self._rate_limiter.check(api_key, rate_limit)

            if not allowed:
                self._log_security_event(
                    action="rate_limit_exceeded",
                    consumer_id=consumer_id,
                    details={
                        "rate_limit": rate_limit,
                        "window_seconds": self.rate_limit_window,
                    },
                )
            return allowed

        except Exception as e:
            logger.error(f"Rate limit check error: {e}")
            return self._rate_limiter.check(api_key)

    # ------------------------------------------------------------------
    # JWT — 委托给 JWTManager
    # ------------------------------------------------------------------

    def generate_jwt_token(self, consumer_id: str) -> str:
        """生成JWT令牌"""
        return self._jwt.generate(consumer_id)

    def verify_jwt_token(self, token: str) -> Optional[Dict[str, Any]]:
        """验证JWT令牌"""
        return self._jwt.verify(token)

    # ------------------------------------------------------------------
    # 权限 & Bot 访问控制（轻量，保留在 Facade）
    # ------------------------------------------------------------------

    def check_permission(self, consumer: Consumer, permission: str) -> bool:
        """检查权限"""
        if consumer.status != "active":
            return False
        if "admin" in consumer.permissions:
            return True
        return permission in consumer.permissions

    def check_bot_access(self, consumer: Consumer, bot_id: str) -> bool:
        """检查Bot访问权限（迁移012后：allowed_bots 已废弃，由 Bot.owner_consumer_id 判定）"""
        if consumer.status != "active":
            return False
        if "admin" in consumer.permissions:
            return True
        return False

    # ------------------------------------------------------------------
    # 加密 / 输入验证 / 清洗（轻量，保留在 Facade）
    # ------------------------------------------------------------------

    def encrypt_sensitive_data(self, data: str) -> str:
        """加密敏感数据"""
        return hashlib.sha256(data.encode()).hexdigest()

    def validate_input(self, data: str, max_length: int = 1000) -> bool:
        """输入验证（H01 修复：依赖 SQLAlchemy 参数化查询防注入）"""
        if not data or len(data) > max_length:
            return False
        return True

    def sanitize_input(self, data: str) -> str:
        """清理输入数据"""
        if not data:
            return data
        sanitized = html.escape(data)
        sanitized = "".join(char for char in sanitized if ord(char) >= 32)
        return sanitized.strip()

    # ------------------------------------------------------------------
    # 审计日志（保留在 Facade，依赖 db_session）
    # ------------------------------------------------------------------

    def log_security_event(
        self,
        action: str,
        consumer_id: Optional[str] = None,
        api_key: Optional[str] = None,
        details: Optional[Dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ):
        """记录安全事件（公共接口）"""
        self._log_security_event(
            action=action,
            consumer_id=consumer_id,
            api_key=api_key,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
        )

    def _log_security_event(
        self,
        action: str,
        consumer_id: Optional[str] = None,
        api_key: Optional[str] = None,
        details: Optional[Dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ):
        """内部安全事件记录"""
        try:
            audit_log = AuditLog(
                consumer_id=consumer_id,
                action=action,
                resource_type="security",
                action_details=details,
                ip_address=ip_address,
                user_agent=user_agent,
                status="success" if "success" in action else "failed",
            )
            self.db.add(audit_log)
            self.db.commit()

            log_level = logging.INFO if "success" in action else logging.WARNING
            logger.log(log_level, f"Security event: {action} - Consumer: {consumer_id}")
        except Exception as e:
            logger.error(f"Failed to log security event: {e}")
            self.db.rollback()

    # ------------------------------------------------------------------
    # 异常检测 & IP 黑名单 — 委托给 AnomalyDetector
    # ------------------------------------------------------------------

    def detect_anomalies(self, consumer_id: str, request_data: Dict[str, Any]) -> bool:
        """异常检测"""
        consumer = (
            self.db.query(Consumer).filter(Consumer.consumer_id == consumer_id).first()
        )

        if not consumer:
            return True  # 未知消费端视为异常

        is_anomaly = self._anomaly.detect(
            consumer_id,
            request_data,
            consumer_rate_limit=consumer.rate_limit,
        )

        if is_anomaly:
            self._log_security_event(
                action="anomaly_detected",
                consumer_id=consumer_id,
                details={"request_data": request_data},
            )
        return is_anomaly

    def blacklist_ip(self, ip_address: str, reason: str, duration_minutes: int = 60):
        """IP黑名单"""
        self._anomaly.blacklist_ip(ip_address, reason, duration_minutes)
        self._log_security_event(
            action="ip_blacklisted",
            details={"ip": ip_address, "reason": reason, "duration": duration_minutes},
        )

    def is_ip_blacklisted(self, ip_address: str) -> bool:
        """检查IP是否在黑名单中"""
        return self._anomaly.is_ip_blacklisted(ip_address)

    # ------------------------------------------------------------------
    # API Key / Secret 生成 & 密码哈希（轻量，保留在 Facade）
    # ------------------------------------------------------------------

    def generate_api_key(self) -> str:
        """生成API Key"""
        return f"fg_{secrets.token_urlsafe(32)}"

    def generate_api_secret(self) -> str:
        """生成API Secret"""
        return secrets.token_urlsafe(64)

    def hash_password(self, password: str) -> str:
        """密码哈希（bcrypt）"""
        return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt()).decode(
            "utf-8"
        )

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        """验证密码（bcrypt）"""
        try:
            return bcrypt.checkpw(
                plain_password.encode("utf-8")[:72],
                hashed_password.encode("utf-8"),
            )
        except Exception:
            return False
