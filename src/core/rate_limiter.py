"""
Rate Limiter for Astra Gateway
Handles request rate limiting with Redis primary and in-memory fallback.
"""

import logging
import threading
from datetime import datetime
from typing import Dict, Optional

import redis

logger = logging.getLogger(__name__)


class RateLimiter:
    """速率限制器 — Redis 优先，内存降级"""

    def __init__(
        self,
        redis_client: Optional[redis.Redis] = None,
        window_seconds: int = 60,
        default_limit: int = 100,
    ):
        self.redis = redis_client
        self.window_seconds = window_seconds
        self.default_limit = default_limit

        # H04: 内存降级计数器（Redis 不可用时使用）
        self._memory_counters: Dict[str, list] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def check(self, api_key: str, rate_limit: Optional[int] = None) -> bool:
        """Return True if the request is within the rate limit."""
        limit = rate_limit or self.default_limit

        if not self.redis:
            return self._check_memory(api_key, limit)

        try:
            return self._check_redis(api_key, limit)
        except Exception as e:
            logger.error(f"Redis rate-limit error, falling back to memory: {e}")
            return self._check_memory(api_key, limit)

    # ------------------------------------------------------------------
    # Redis implementation
    # ------------------------------------------------------------------

    def _check_redis(self, api_key: str, limit: int) -> bool:
        key = f"rate_limit:{api_key}"
        now = datetime.utcnow().timestamp()

        pipe = self.redis.pipeline()
        pipe.zremrangebyscore(key, 0, now - self.window_seconds)
        pipe.zcard(key)
        pipe.zadd(key, {str(now): now})
        pipe.expire(key, self.window_seconds)
        results = pipe.execute()

        current_requests = results[1]
        return current_requests < limit

    # ------------------------------------------------------------------
    # In-memory fallback (H04)
    # ------------------------------------------------------------------

    def _check_memory(self, api_key: str, limit: int) -> bool:
        now = datetime.utcnow().timestamp()
        cutoff = now - self.window_seconds

        with self._lock:
            timestamps = self._memory_counters.get(api_key, [])
            # 清理过期记录 — 返回新列表，不修改原列表
            active = [t for t in timestamps if t > cutoff]

            if len(active) >= limit:
                self._memory_counters[api_key] = active
                return False

            self._memory_counters[api_key] = [*active, now]
            return True
