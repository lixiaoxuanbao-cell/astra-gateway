"""
Unit tests for RateLimiter
"""

import os
from unittest.mock import MagicMock

import pytest

# Ensure JWT_SECRET_KEY is set before any import touches SecurityManager
os.environ.setdefault(
    "JWT_SECRET_KEY", "test-secret-key-that-is-at-least-32-chars-long!!"
)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("ENCRYPTION_KEY", "dGVzdC1lbmNyeXB0aW9uLWtleS0xMjM0NTY3ODk=")

from src.core.rate_limiter import RateLimiter


class TestRateLimiterMemory:
    """Tests for in-memory fallback rate limiting."""

    def test_allows_requests_under_limit(self):
        limiter = RateLimiter(redis_client=None, default_limit=5)
        for _ in range(5):
            assert limiter.check("key_a") is True

    def test_blocks_requests_over_limit(self):
        limiter = RateLimiter(redis_client=None, default_limit=3)
        for _ in range(3):
            limiter.check("key_a")
        assert limiter.check("key_a") is False

    def test_custom_limit_overrides_default(self):
        limiter = RateLimiter(redis_client=None, default_limit=100)
        for _ in range(2):
            limiter.check("key_b", rate_limit=2)
        assert limiter.check("key_b", rate_limit=2) is False

    def test_different_keys_are_independent(self):
        limiter = RateLimiter(redis_client=None, default_limit=1)
        assert limiter.check("key_x") is True
        assert limiter.check("key_y") is True
        # Both exhausted
        assert limiter.check("key_x") is False
        assert limiter.check("key_y") is False


class TestRateLimiterRedis:
    """Tests for Redis-backed rate limiting."""

    @pytest.fixture
    def redis_mock(self):
        mock = MagicMock()
        pipe = MagicMock()
        mock.pipeline.return_value = pipe
        # zremrangebyscore, zcard (returns count), zadd, expire
        pipe.execute.return_value = [None, 0, None, None]
        return mock

    def test_allows_when_under_limit(self, redis_mock):
        limiter = RateLimiter(redis_client=redis_mock, default_limit=10)
        assert limiter.check("key_r") is True

    def test_blocks_when_at_limit(self, redis_mock):
        pipe = redis_mock.pipeline.return_value
        pipe.execute.return_value = [None, 10, None, None]
        limiter = RateLimiter(redis_client=redis_mock, default_limit=10)
        assert limiter.check("key_r") is False

    def test_falls_back_to_memory_on_redis_error(self, redis_mock):
        pipe = redis_mock.pipeline.return_value
        pipe.execute.side_effect = Exception("Redis down")
        limiter = RateLimiter(redis_client=redis_mock, default_limit=100)
        # Should not raise, falls back to memory
        assert limiter.check("key_r") is True
