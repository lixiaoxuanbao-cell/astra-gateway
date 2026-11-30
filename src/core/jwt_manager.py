"""
JWT Manager for Astra Gateway
Handles JWT token generation and verification.
"""

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

import jwt as pyjwt

logger = logging.getLogger(__name__)


class JWTManager:
    """JWT 令牌管理器"""

    def __init__(
        self,
        secret: Optional[str] = None,
        algorithm: str = "HS256",
        expire_minutes: int = 30,
    ):
        self.secret = secret or os.environ.get("JWT_SECRET_KEY")
        if not self.secret or len(self.secret) < 32:
            raise RuntimeError(
                "JWT_SECRET_KEY environment variable must be set and at least 32 characters. "
                "Generate with: python -c 'import secrets; print(secrets.token_urlsafe(48))'"
            )
        self.algorithm = algorithm
        self.expire_minutes = expire_minutes

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def generate(self, consumer_id: str) -> str:
        """生成 JWT 令牌"""
        try:
            expire = datetime.utcnow() + timedelta(minutes=self.expire_minutes)
            payload = {
                "consumer_id": consumer_id,
                "exp": expire,
                "iat": datetime.utcnow(),
            }
            return pyjwt.encode(payload, self.secret, algorithm=self.algorithm)
        except Exception as e:
            logger.error(f"JWT token generation error: {e}")
            raise

    def verify(self, token: str) -> Optional[Dict[str, Any]]:
        """验证 JWT 令牌，返回 payload 或 None"""
        try:
            return pyjwt.decode(token, self.secret, algorithms=[self.algorithm])
        except pyjwt.ExpiredSignatureError:
            logger.warning("JWT token expired")
            return None
        except pyjwt.InvalidTokenError as e:
            logger.warning(f"Invalid JWT token: {e}")
            return None
