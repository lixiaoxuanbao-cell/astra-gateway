"""
错误恢复管理器

提供：
- 错误自动分类（网络/权限/超时/系统）
- 按类型执行恢复策略
- 错误历史记录（上限 100 条）
"""

import logging
import traceback
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_HISTORY = 100


class ErrorType(Enum):
    """错误类型枚举"""

    NETWORK = "network"
    PERMISSION = "permission"
    TIMEOUT = "timeout"
    SYSTEM = "system"


# 关键词 → 错误类型映射
_CLASSIFY_RULES = [
    (
        ("network", "connect", "disconnect", "connection reset", "broken pipe"),
        ErrorType.NETWORK,
    ),
    (
        ("permission", "access denied", "scope", "forbidden", "401", "403"),
        ErrorType.PERMISSION,
    ),
    (("timeout", "time out", "timed out", "deadline"), ErrorType.TIMEOUT),
]


def classify_error(error: Exception) -> ErrorType:
    """根据错误信息关键词自动分类"""
    msg = str(error).lower()
    for keywords, error_type in _CLASSIFY_RULES:
        if any(kw in msg for kw in keywords):
            return error_type
    return ErrorType.SYSTEM


class ErrorRecoveryManager:
    """错误恢复管理器"""

    def __init__(self):
        self._history: List[dict] = []
        self._strategies: Dict[ErrorType, Callable] = {
            ErrorType.NETWORK: self._handle_network,
            ErrorType.PERMISSION: self._handle_permission,
            ErrorType.TIMEOUT: self._handle_timeout,
            ErrorType.SYSTEM: self._handle_system,
        }

    @property
    def history(self) -> List[dict]:
        return list(self._history)

    def handle_error(self, error: Exception, context: Optional[Any] = None) -> bool:
        """处理错误并尝试恢复。返回是否恢复成功。"""
        error_type = classify_error(error)

        record = {
            "type": error_type.value,
            "message": str(error),
            "timestamp": datetime.now().isoformat(),
            "context": str(context) if context else None,
        }
        self._history.append(record)
        if len(self._history) > MAX_HISTORY:
            self._history = self._history[-MAX_HISTORY:]

        strategy = self._strategies.get(error_type)
        if not strategy:
            return False

        try:
            strategy(error, context)
            logger.info(f"[error_recovery] {error_type.value} 恢复成功")
            return True
        except Exception as recovery_err:
            logger.error(
                f"[error_recovery] {error_type.value} 恢复失败: {recovery_err}"
            )
            return False

    # -- 恢复策略 --

    def _handle_network(self, error: Exception, context: Any):
        """网络错误：记录并等待重连管理器接管"""
        logger.warning(f"[error_recovery] 网络错误: {error}")

    def _handle_permission(self, error: Exception, context: Any):
        """权限错误：仅记录，需人工干预"""
        logger.error(f"[error_recovery] 权限错误（需手动处理）: {error}")

    def _handle_timeout(self, error: Exception, context: Any):
        """超时错误：记录"""
        logger.warning(f"[error_recovery] 超时错误: {error}")

    def _handle_system(self, error: Exception, context: Any):
        """系统错误：记录详细堆栈"""
        logger.error(
            f"[error_recovery] 系统错误: {error}\n" f"{traceback.format_exc()}"
        )
