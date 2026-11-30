import threading
import time
from typing import Optional


class TokenBucket:
    """令牌桶算法实现，用于飞书 API 限流。"""

    def __init__(self, capacity: int, fill_rate: float):
        self.capacity = float(capacity)
        self._tokens = float(capacity)
        self.fill_rate = float(fill_rate)
        self.last_ts = time.monotonic()
        self._lock = threading.Lock()

    def consume(self, tokens: int = 1) -> bool:
        with self._lock:
            now = time.monotonic()
            # 补充令牌
            delta = now - self.last_ts
            self._tokens = min(self.capacity, self._tokens + delta * self.fill_rate)
            self.last_ts = now

            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False

    def wait(self, tokens: int = 1, timeout: Optional[float] = None):
        """阻塞直到获得令牌或超时"""
        start = time.monotonic()
        while not self.consume(tokens):
            if timeout is not None and (time.monotonic() - start) > timeout:
                return False
            time.sleep(0.1)
        return True


# 飞书 API 限流配置参考
# 消息发送频率限制一般为 5 QPS/机器人，这里预设 3 QPS 以保安全
default_rate_limiter = TokenBucket(capacity=5, fill_rate=3)
