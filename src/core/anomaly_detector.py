"""
Anomaly Detector for Astra Gateway
Handles request anomaly detection and IP blacklist management.
"""

import logging
from datetime import datetime
from typing import Any, Dict, Optional

import redis

logger = logging.getLogger(__name__)


class AnomalyDetector:
    """异常检测 + IP 黑名单"""

    def __init__(
        self,
        redis_client: Optional[redis.Redis] = None,
        default_rate_limit: int = 100,
    ):
        self.redis = redis_client
        self.default_rate_limit = default_rate_limit

    # ------------------------------------------------------------------
    # Anomaly detection
    # ------------------------------------------------------------------

    def detect(
        self,
        consumer_id: str,
        request_data: Dict[str, Any],
        consumer_rate_limit: Optional[int] = None,
    ) -> bool:
        """Return True if the request looks anomalous."""
        try:
            rate_limit = consumer_rate_limit or self.default_rate_limit

            if self._is_high_frequency(consumer_id, rate_limit):
                return True

            if self._is_unusual_timing(request_data):
                return True

            return False

        except Exception as e:
            logger.error(f"Anomaly detection error: {e}")
            return False

    # ------------------------------------------------------------------
    # IP blacklist
    # ------------------------------------------------------------------

    def blacklist_ip(
        self, ip_address: str, reason: str, duration_minutes: int = 60
    ) -> None:
        """将 IP 加入黑名单"""
        if not self.redis:
            return

        try:
            key = f"blacklist:ip:{ip_address}"
            self.redis.setex(key, duration_minutes * 60, reason)
            logger.warning(
                f"IP blacklisted: {ip_address}, reason={reason}, "
                f"duration={duration_minutes}m"
            )
        except Exception as e:
            logger.error(f"IP blacklist error: {e}")

    def is_ip_blacklisted(self, ip_address: str) -> bool:
        """检查 IP 是否在黑名单中"""
        if not self.redis:
            return False

        try:
            key = f"blacklist:ip:{ip_address}"
            return self.redis.exists(key) > 0
        except Exception as e:
            logger.error(f"IP blacklist check error: {e}")
            return False

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_high_frequency(self, consumer_id: str, rate_limit: int) -> bool:
        if not self.redis:
            return False

        key = f"request_pattern:{consumer_id}"
        recent_requests = self.redis.llen(key)
        return recent_requests > rate_limit * 2

    @staticmethod
    def _is_unusual_timing(request_data: Dict[str, Any]) -> bool:
        current_hour = datetime.utcnow().hour
        return current_hour < 6 and request_data.get("message_count", 0) > 10
