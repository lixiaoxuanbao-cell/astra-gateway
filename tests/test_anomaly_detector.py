"""
Unit tests for AnomalyDetector
"""

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault(
    "JWT_SECRET_KEY", "test-secret-key-that-is-at-least-32-chars-long!!"
)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("ENCRYPTION_KEY", "dGVzdC1lbmNyeXB0aW9uLWtleS0xMjM0NTY3ODk=")

from src.core.anomaly_detector import AnomalyDetector


class TestAnomalyDetectorNoRedis:
    """Tests without Redis (memory-only mode)."""

    def test_normal_request_not_anomalous(self):
        detector = AnomalyDetector(redis_client=None)
        assert detector.detect("c1", {"message_count": 1}) is False

    def test_unusual_timing_detected(self):
        """Requests at 3am with high message count are flagged."""
        from datetime import datetime
        from unittest.mock import patch

        fake_now = datetime(2026, 1, 1, 3, 0, 0)  # 3am UTC
        with patch("src.core.anomaly_detector.datetime") as mock_dt:
            mock_dt.utcnow.return_value = fake_now
            detector = AnomalyDetector(redis_client=None)
            assert detector.detect("c1", {"message_count": 15}) is True

    def test_normal_timing_not_flagged(self):
        from datetime import datetime
        from unittest.mock import patch

        fake_now = datetime(2026, 1, 1, 10, 0, 0)  # 10am UTC
        with patch("src.core.anomaly_detector.datetime") as mock_dt:
            mock_dt.utcnow.return_value = fake_now
            detector = AnomalyDetector(redis_client=None)
            assert detector.detect("c1", {"message_count": 15}) is False


class TestAnomalyDetectorWithRedis:
    """Tests with Redis mock."""

    @pytest.fixture
    def redis_mock(self):
        return MagicMock()

    def test_high_frequency_detected(self, redis_mock):
        redis_mock.llen.return_value = 250  # > 100 * 2
        detector = AnomalyDetector(redis_client=redis_mock, default_rate_limit=100)
        assert detector.detect("c1", {}) is True

    def test_normal_frequency_not_flagged(self, redis_mock):
        from datetime import datetime
        from unittest.mock import patch

        redis_mock.llen.return_value = 50
        fake_now = datetime(2026, 1, 1, 10, 0, 0)
        with patch("src.core.anomaly_detector.datetime") as mock_dt:
            mock_dt.utcnow.return_value = fake_now
            detector = AnomalyDetector(redis_client=redis_mock, default_rate_limit=100)
            assert detector.detect("c1", {"message_count": 1}) is False


class TestIPBlacklist:
    """Tests for IP blacklist management."""

    @pytest.fixture
    def redis_mock(self):
        return MagicMock()

    def test_blacklist_ip(self, redis_mock):
        detector = AnomalyDetector(redis_client=redis_mock)
        detector.blacklist_ip("1.2.3.4", "abuse", duration_minutes=30)
        redis_mock.setex.assert_called_once_with("blacklist:ip:1.2.3.4", 1800, "abuse")

    def test_blacklist_ip_no_redis(self):
        detector = AnomalyDetector(redis_client=None)
        # Should not raise
        detector.blacklist_ip("1.2.3.4", "abuse")

    def test_is_blacklisted_true(self, redis_mock):
        redis_mock.exists.return_value = 1
        detector = AnomalyDetector(redis_client=redis_mock)
        assert detector.is_ip_blacklisted("1.2.3.4") is True

    def test_is_blacklisted_false(self, redis_mock):
        redis_mock.exists.return_value = 0
        detector = AnomalyDetector(redis_client=redis_mock)
        assert detector.is_ip_blacklisted("1.2.3.4") is False

    def test_is_blacklisted_no_redis(self):
        detector = AnomalyDetector(redis_client=None)
        assert detector.is_ip_blacklisted("1.2.3.4") is False

    def test_redis_error_returns_false(self, redis_mock):
        redis_mock.exists.side_effect = Exception("Redis down")
        detector = AnomalyDetector(redis_client=redis_mock)
        assert detector.is_ip_blacklisted("1.2.3.4") is False
