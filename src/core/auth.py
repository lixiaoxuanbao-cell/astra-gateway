"""
统一管理员认证依赖（C02 安全修复 + TD-14 安全加固）
所有需要管理员权限的端点统一使用此模块

TD-14: ADMIN_TOKEN 不再允许缺失或使用弱默认值，启动时强制校验。
"""

import hmac
import logging
import os
from typing import Optional

from fastapi import Header, HTTPException

logger = logging.getLogger(__name__)

# 已知的弱/默认 token，禁止在任何环境使用
_WEAK_TOKENS = frozenset(
    {
        "admin-secret-token-change-in-production",
        "your-admin-token",
        "admin",
        "admin-token",
        "change-me",
        "changeme",
        "test-token",
    }
)

_MIN_TOKEN_LENGTH = 16

# 读取 ADMIN_TOKEN，延迟到函数调用时校验，避免 import 时崩溃导致 MCP 进程退出
_admin_token = os.environ.get("ADMIN_TOKEN")


def _check_token_strength(token: Optional[str]) -> Optional[str]:
    """检查 token 强度，返回错误消息或 None（表示通过）"""
    if not token:
        return (
            "ADMIN_TOKEN environment variable is not set. "
            "It must be set to a strong, unique value (>= 16 characters)."
        )
    if len(token) < _MIN_TOKEN_LENGTH:
        return (
            f"ADMIN_TOKEN is too short ({len(token)} chars). "
            f"Minimum length is {_MIN_TOKEN_LENGTH} characters."
        )
    if token in _WEAK_TOKENS:
        return (
            "ADMIN_TOKEN is set to a known weak/default value. "
            "Generate a strong token: python3 -c "
            "'import secrets; print(secrets.token_urlsafe(48))'"
        )
    return None


def validate_admin_token_at_startup() -> None:
    """启动时校验 ADMIN_TOKEN，失败则 fail-fast。

    应在 FastAPI lifespan 或进程入口处调用。
    """
    error = _check_token_strength(_admin_token)
    if error is not None:
        logger.critical(error)
        raise RuntimeError(error)
    logger.info("ADMIN_TOKEN validated successfully at startup")


def get_admin_token() -> str:
    """获取管理员令牌（含延迟校验，兜底保护）"""
    error = _check_token_strength(_admin_token)
    if error is not None:
        logger.critical(error)
        raise RuntimeError(error)
    # _admin_token 已通过 None 检查，类型安全
    return _admin_token  # type: ignore[return-value]


async def verify_admin(x_admin_token: str = Header(...)) -> bool:
    """FastAPI 依赖：验证管理员令牌"""
    error = _check_token_strength(_admin_token)
    if error is not None:
        logger.critical(
            "ADMIN_TOKEN is not configured properly. "
            "Cannot verify admin credentials."
        )
        raise HTTPException(
            status_code=503,
            detail="Service misconfigured: admin authentication unavailable",
        )
    if not hmac.compare_digest(x_admin_token, _admin_token):  # type: ignore[arg-type]
        logger.warning("Admin authentication failed: invalid token")
        raise HTTPException(status_code=403, detail="Invalid admin token")
    return True
