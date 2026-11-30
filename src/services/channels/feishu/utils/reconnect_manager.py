"""
连接级重连管理器

提供：
- 状态机管理（DISCONNECTED → CONNECTING → CONNECTED / ERROR）
- 指数退避重连
- 线程安全
"""

import logging
import threading
import time
from enum import Enum

logger = logging.getLogger(__name__)


class ConnectionState(Enum):
    """连接状态枚举"""

    DISCONNECTED = 0
    CONNECTING = 1
    CONNECTED = 2
    ERROR = 3


class ReconnectManager:
    """连接重连管理器（线程安全）"""

    def __init__(self, test_func, max_retries: int = 5, base_delay: int = 2):
        """
        参数：
            test_func: 连接测试回调，成功无异常，失败抛异常
            max_retries: 最大重试次数
            base_delay: 退避基数（秒）
        """
        self._test_func = test_func
        self._max_retries = max_retries
        self._base_delay = base_delay
        self._state = ConnectionState.DISCONNECTED
        self._retry_count = 0
        self._lock = threading.Lock()

    @property
    def state(self) -> ConnectionState:
        with self._lock:
            return self._state

    @property
    def retry_count(self) -> int:
        with self._lock:
            return self._retry_count

    def ensure_connection(self) -> bool:
        """确保连接有效，失败时自动重连。返回是否连接成功。"""
        with self._lock:
            if self._state == ConnectionState.CONNECTED:
                return True
            if self._state == ConnectionState.CONNECTING:
                # 另一个线程正在重连，不重复触发
                return False
            self._state = ConnectionState.CONNECTING

        # 重连循环（锁外执行，避免阻塞其他线程）
        while self._retry_count < self._max_retries:
            try:
                logger.info(
                    f"[reconnect] 尝试重连 "
                    f"({self._retry_count + 1}/{self._max_retries})"
                )
                self._test_func()

                with self._lock:
                    self._state = ConnectionState.CONNECTED
                    self._retry_count = 0
                logger.info("[reconnect] 重连成功")
                return True

            except Exception as e:
                self._retry_count += 1
                logger.warning(f"[reconnect] 重连失败: {e}")

                if self._retry_count < self._max_retries:
                    wait = self._base_delay * (2**self._retry_count)
                    logger.info(f"[reconnect] {wait}s 后重试...")
                    time.sleep(wait)

        with self._lock:
            self._state = ConnectionState.ERROR
        logger.error(f"[reconnect] 已达最大重试次数 ({self._max_retries})，放弃重连")
        return False

    def on_disconnect(self):
        """外部通知连接断开，重置状态以允许下次重连。"""
        with self._lock:
            self._state = ConnectionState.DISCONNECTED
            self._retry_count = 0
        logger.info("[reconnect] 连接已标记为断开")

    def mark_connected(self):
        """外部确认连接成功（如初始化时）。"""
        with self._lock:
            self._state = ConnectionState.CONNECTED
            self._retry_count = 0
