"""
数据脱敏工具模块（C10）

提供统一的敏感数据脱敏函数，避免各模块内联脱敏逻辑分散且不一致。
"""


def mask_api_key(key: str, visible_chars: int = 8) -> str:
    """
    将 API Key 脱敏显示

    保留前 visible_chars 个字符，其余用 *** 替代。
    例如：fg_abc123***

    Args:
        key: 原始 API Key
        visible_chars: 保留可见的字符数，默认 8

    Returns:
        脱敏后的字符串
    """
    if not key or len(key) <= visible_chars:
        return "***"
    return f"{key[:visible_chars]}***"


def mask_secret(secret: str, visible_chars: int = 4) -> str:
    """
    将 Secret / Token 脱敏显示

    比 API Key 更严格，默认只保留前 4 个字符。

    Args:
        secret: 原始 Secret
        visible_chars: 保留可见的字符数，默认 4

    Returns:
        脱敏后的字符串
    """
    if not secret or len(secret) <= visible_chars:
        return "***"
    return f"{secret[:visible_chars]}***"
