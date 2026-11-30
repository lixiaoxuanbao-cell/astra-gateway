"""
Unit tests for JWTManager
"""

import os
import time
from unittest.mock import patch

import pytest

os.environ.setdefault(
    "JWT_SECRET_KEY", "test-secret-key-that-is-at-least-32-chars-long!!"
)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("ENCRYPTION_KEY", "dGVzdC1lbmNyeXB0aW9uLWtleS0xMjM0NTY3ODk=")

from src.core.jwt_manager import JWTManager


class TestJWTManager:
    """Tests for JWT token generation and verification."""

    @pytest.fixture
    def jwt_mgr(self):
        return JWTManager(
            secret="test-secret-key-that-is-at-least-32-chars-long!!",
            expire_minutes=30,
        )

    def test_generate_returns_string(self, jwt_mgr):
        token = jwt_mgr.generate("consumer_1")
        assert isinstance(token, str)
        assert len(token) > 0

    def test_roundtrip(self, jwt_mgr):
        token = jwt_mgr.generate("consumer_1")
        payload = jwt_mgr.verify(token)
        assert payload is not None
        assert payload["consumer_id"] == "consumer_1"

    def test_verify_invalid_token(self, jwt_mgr):
        assert jwt_mgr.verify("not.a.token") is None

    def test_verify_expired_token(self):
        mgr = JWTManager(
            secret="test-secret-key-that-is-at-least-32-chars-long!!",
            expire_minutes=0,  # expires immediately
        )
        token = mgr.generate("consumer_1")
        # Token with 0-minute expiry is already expired
        time.sleep(1)
        assert mgr.verify(token) is None

    def test_rejects_short_secret(self):
        with pytest.raises(RuntimeError, match="at least 32 characters"):
            JWTManager(secret="short")

    def test_rejects_missing_secret(self):
        with patch.dict(os.environ, {"JWT_SECRET_KEY": ""}, clear=False):
            with pytest.raises(RuntimeError):
                JWTManager(secret=None)

    def test_different_secrets_cannot_verify(self):
        mgr_a = JWTManager(secret="a" * 32)
        mgr_b = JWTManager(secret="b" * 32)
        token = mgr_a.generate("consumer_1")
        assert mgr_b.verify(token) is None
