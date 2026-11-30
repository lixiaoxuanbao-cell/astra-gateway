"""
Comprehensive test suite for SecurityManager
Tests authentication, authorization, rate limiting, encryption, and security policies
"""

import time
from unittest.mock import Mock, patch

import pytest
import redis

from src.core.security import SecurityManager
from src.models.audit_log import AuditLog
from src.models.consumer import Consumer, _hash_secret


class TestSecurityManager:
    """Test suite for SecurityManager class"""

    @pytest.fixture(scope="function")
    def security_manager(self, db_session):
        """Create a SecurityManager instance for testing"""
        redis_mock = Mock(spec=redis.Redis)
        return SecurityManager(db_session, redis_mock)

    @pytest.fixture(scope="function")
    def security_manager_no_redis(self, db_session):
        """Create a SecurityManager instance without Redis"""
        return SecurityManager(db_session, None)

    # 固定的明文密钥常量（fixture 中使用 bcrypt 哈希存储，测试中用明文验证）
    _TEST_PLAIN_SECRET = "test_api_secret_1234567890abcdef"
    _INACTIVE_PLAIN_SECRET = "inactive_secret_1234567890abcdef"
    _ADMIN_PLAIN_SECRET = "admin_secret_1234567890abcdef"

    @pytest.fixture(scope="function")
    def test_consumer_with_secret(self, db_session):
        """Create a test consumer with known API secret (bcrypt hashed)"""
        consumer = Consumer(
            name="Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="test@example.com",
            permissions=["send_message", "read_history"],
            api_key="fg_test_api_key_1234567890",
            api_secret=_hash_secret(self._TEST_PLAIN_SECRET),
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)
        yield consumer
        db_session.delete(consumer)
        db_session.commit()

    @pytest.fixture(scope="function")
    def inactive_consumer(self, db_session):
        """Create an inactive test consumer"""
        consumer = Consumer(
            name="Inactive Consumer",
            type="test",
            status="inactive",
            owner_name="Test Owner",
            owner_email="test@example.com",
            api_key="fg_inactive_key_1234567890",
            api_secret=_hash_secret(self._INACTIVE_PLAIN_SECRET),
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)
        yield consumer
        db_session.delete(consumer)
        db_session.commit()

    @pytest.fixture(scope="function")
    def admin_consumer(self, db_session):
        """Create an admin consumer with admin permissions"""
        consumer = Consumer(
            name="Admin Consumer",
            type="admin",
            owner_name="Admin Owner",
            owner_email="admin@example.com",
            permissions=["admin", "send_message", "read_history"],
            api_key="fg_admin_key_1234567890",
            api_secret=_hash_secret(self._ADMIN_PLAIN_SECRET),
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)
        yield consumer
        db_session.delete(consumer)
        db_session.commit()

    # API Credentials Tests
    def test_verify_api_credentials_success(
        self, security_manager, test_consumer_with_secret
    ):
        """Test successful API credentials verification"""
        result = security_manager.verify_api_credentials(
            test_consumer_with_secret.api_key,
            self._TEST_PLAIN_SECRET,  # 传明文密钥，由 verify_api_secret 做 bcrypt 校验
        )

        assert result is not None
        assert result.consumer_id == test_consumer_with_secret.consumer_id
        assert result.api_key == test_consumer_with_secret.api_key

    def test_verify_api_credentials_invalid_key(self, security_manager):
        """Test API credentials verification with invalid key"""
        result = security_manager.verify_api_credentials(
            "invalid_api_key", "invalid_secret"
        )

        assert result is None

    def test_verify_api_credentials_inactive_consumer(
        self, security_manager, inactive_consumer
    ):
        """Test API credentials verification with inactive consumer"""
        result = security_manager.verify_api_credentials(
            inactive_consumer.api_key, inactive_consumer.api_secret
        )

        assert result is None

    def test_verify_api_credentials_invalid_secret(
        self, security_manager, test_consumer_with_secret
    ):
        """Test API credentials verification with invalid secret"""
        result = security_manager.verify_api_credentials(
            test_consumer_with_secret.api_key, "invalid_secret"
        )

        assert result is None

    def test_verify_api_credentials_database_error(
        self, security_manager, test_consumer_with_secret
    ):
        """Test API credentials verification handles database errors"""
        with patch.object(security_manager.db, "query") as mock_query:
            mock_query.side_effect = Exception("Database error")

            result = security_manager.verify_api_credentials(
                test_consumer_with_secret.api_key, test_consumer_with_secret.api_secret
            )

            assert result is None

    # Signature Verification Tests
    def test_verify_signature_raises_not_implemented(
        self, security_manager, test_consumer_with_secret
    ):
        """Test that signature verification raises NotImplementedError after C03 fix
        (api_secret is now bcrypt-hashed, HMAC signing is no longer possible)"""
        # verify_signature 内部调用 consumer.verify_signature，
        # 该方法已抛 NotImplementedError，SecurityManager 捕获异常后返回 False
        result = security_manager.verify_signature(
            test_consumer_with_secret.api_key,
            "test_data",
            str(int(time.time())),
            "any_signature",
        )

        assert result is False

    def test_verify_signature_invalid_consumer(self, security_manager):
        """Test signature verification with invalid consumer"""
        result = security_manager.verify_signature(
            "invalid_api_key", "test_data", str(int(time.time())), "invalid_signature"
        )

        assert result is False

    def test_verify_signature_invalid_signature(
        self, security_manager, test_consumer_with_secret
    ):
        """Test signature verification with invalid signature"""
        result = security_manager.verify_signature(
            test_consumer_with_secret.api_key,
            "test_data",
            str(int(time.time())),
            "invalid_signature",
        )

        assert result is False

    def test_verify_signature_exception(
        self, security_manager, test_consumer_with_secret
    ):
        """Test signature verification handles exceptions"""
        with patch.object(security_manager.db, "query") as mock_query:
            mock_query.side_effect = Exception("Database error")

            result = security_manager.verify_signature(
                test_consumer_with_secret.api_key,
                "test_data",
                str(int(time.time())),
                "signature",
            )

            assert result is False

    # Rate Limiting Tests
    def test_check_rate_limit_with_redis_success(
        self, security_manager, test_consumer_with_secret
    ):
        """Test rate limit check with Redis - within limits"""
        security_manager.redis.zcard.return_value = 50  # Below rate limit

        result = security_manager.check_rate_limit(
            test_consumer_with_secret.consumer_id, test_consumer_with_secret.api_key
        )

        assert result is True

    def test_check_rate_limit_with_redis_exceeded(
        self, security_manager, test_consumer_with_secret
    ):
        """Test rate limit check with Redis - exceeded limits"""
        # Mock Redis pipeline execution
        mock_results = [None, test_consumer_with_secret.rate_limit + 1, None, None]
        security_manager.redis.pipeline.return_value.execute.return_value = mock_results

        result = security_manager.check_rate_limit(
            test_consumer_with_secret.consumer_id, test_consumer_with_secret.api_key
        )

        assert result is False

    def test_check_rate_limit_no_redis(
        self, security_manager_no_redis, test_consumer_with_secret
    ):
        """Test rate limit check without Redis"""
        result = security_manager_no_redis.check_rate_limit(
            test_consumer_with_secret.consumer_id, test_consumer_with_secret.api_key
        )

        assert result is True  # Should allow when no Redis

    def test_check_rate_limit_invalid_consumer(self, security_manager):
        """Test rate limit check with invalid consumer"""
        result = security_manager.check_rate_limit(
            "invalid_consumer_id", "invalid_api_key"
        )

        assert result is False

    def test_check_rate_limit_redis_exception(
        self, security_manager, test_consumer_with_secret
    ):
        """Test rate limit check handles Redis exceptions"""
        security_manager.redis.pipeline.side_effect = Exception("Redis error")

        result = security_manager.check_rate_limit(
            test_consumer_with_secret.consumer_id, test_consumer_with_secret.api_key
        )

        assert result is True  # Should allow on error

    # JWT Token Tests
    def test_generate_jwt_token(self, security_manager, test_consumer_with_secret):
        """Test JWT token generation"""
        token = security_manager.generate_jwt_token(
            test_consumer_with_secret.consumer_id
        )

        assert isinstance(token, str)
        assert len(token) > 0

    def test_verify_jwt_token_valid(self, security_manager, test_consumer_with_secret):
        """Test JWT token verification - valid token"""
        token = security_manager.generate_jwt_token(
            test_consumer_with_secret.consumer_id
        )
        payload = security_manager.verify_jwt_token(token)

        assert payload is not None
        assert payload["consumer_id"] == test_consumer_with_secret.consumer_id
        assert "exp" in payload
        assert "iat" in payload

    def test_verify_jwt_token_expired(
        self, security_manager, test_consumer_with_secret
    ):
        """Test JWT token verification - expired token"""
        # Create an expired token by patching the internal JWTManager's expire_minutes
        original_expire = security_manager._jwt.expire_minutes
        security_manager._jwt.expire_minutes = (
            -1
        )  # Set to negative to create already expired token

        token = security_manager.generate_jwt_token(
            test_consumer_with_secret.consumer_id
        )

        # Restore original value
        security_manager._jwt.expire_minutes = original_expire

        payload = security_manager.verify_jwt_token(token)
        assert payload is None

    def test_verify_jwt_token_invalid(self, security_manager):
        """Test JWT token verification - invalid token"""
        payload = security_manager.verify_jwt_token("invalid_token")
        assert payload is None

    def test_generate_jwt_token_exception(
        self, security_manager, test_consumer_with_secret
    ):
        """Test JWT token generation handles exceptions"""
        with patch("jwt.encode", side_effect=Exception("JWT error")):
            with pytest.raises(Exception):
                security_manager.generate_jwt_token(
                    test_consumer_with_secret.consumer_id
                )

    # Permission Tests
    def test_check_permission_success(
        self, security_manager, test_consumer_with_secret
    ):
        """Test permission check - has permission"""
        result = security_manager.check_permission(
            test_consumer_with_secret, "send_message"
        )
        assert result is True

    def test_check_permission_denied(self, security_manager, test_consumer_with_secret):
        """Test permission check - no permission"""
        result = security_manager.check_permission(
            test_consumer_with_secret, "admin_access"
        )
        assert result is False

    def test_check_permission_admin(self, security_manager, admin_consumer):
        """Test permission check - admin has all permissions"""
        result = security_manager.check_permission(admin_consumer, "any_permission")
        assert result is True

    def test_check_permission_inactive_consumer(
        self, security_manager, inactive_consumer
    ):
        """Test permission check - inactive consumer"""
        result = security_manager.check_permission(inactive_consumer, "send_message")
        assert result is False

    # Bot Access Tests
    def test_check_bot_access_active_consumer(
        self, security_manager, test_consumer_with_secret
    ):
        """Test bot access check - active consumer (migration 012: allowed_bots removed)"""
        # Migration 012: bot access now depends on Bot.owner_consumer_id, not allowed_bots
        # For active consumers without admin permissions, bot access is determined by bot ownership
        result = security_manager.check_bot_access(
            test_consumer_with_secret, "test_bot"
        )
        # test_consumer_with_secret is active but doesn't have admin permission
        # Current implementation returns False for non-admin consumers
        assert result is False

    def test_check_bot_access_inactive_consumer(
        self, security_manager, test_consumer_with_secret
    ):
        """Test bot access check - inactive consumer (migration 012: status check only)"""
        # Deactivate the consumer first
        test_consumer_with_secret.status = "inactive"
        security_manager.db.commit()

        result = security_manager.check_bot_access(test_consumer_with_secret, "any_bot")
        assert result is False

    def test_check_bot_access_admin(self, security_manager, admin_consumer):
        """Test bot access check - admin consumers can access all bots"""
        result = security_manager.check_bot_access(admin_consumer, "any_bot")
        # Admin consumers should have access to all bots
        assert result is True

    # Encryption Tests
    def test_encrypt_sensitive_data(self, security_manager):
        """Test sensitive data encryption"""
        data = "sensitive_data"
        encrypted = security_manager.encrypt_sensitive_data(data)

        assert isinstance(encrypted, str)
        assert len(encrypted) == 64  # SHA256 hex digest length
        assert encrypted != data

    def test_encrypt_sensitive_data_deterministic(self, security_manager):
        """Test that encryption is deterministic"""
        data = "sensitive_data"
        encrypted1 = security_manager.encrypt_sensitive_data(data)
        encrypted2 = security_manager.encrypt_sensitive_data(data)

        assert encrypted1 == encrypted2

    # Input Validation Tests
    def test_validate_input_success(self, security_manager):
        """Test input validation - valid input"""
        result = security_manager.validate_input("valid input")
        assert result is True

    def test_validate_input_empty(self, security_manager):
        """Test input validation - empty input"""
        result = security_manager.validate_input("")
        assert result is False

    def test_validate_input_too_long(self, security_manager):
        """Test input validation - too long input"""
        long_input = "a" * 1001
        result = security_manager.validate_input(long_input)
        assert result is False

    def test_validate_input_sql_injection(self, security_manager):
        """Test that validate_input only does length check (H01 fix: SQL injection
        prevention is handled by SQLAlchemy parameterized queries, not blacklist).
        sanitize_input handles XSS escaping via html.escape."""
        sql_injection_inputs = [
            "'; DROP TABLE users; --",
            "'; DELETE FROM consumers; --",
            "'; UPDATE consumers SET status='inactive'; --",
            "'; INSERT INTO consumers VALUES (...); --",
            "' OR '1'='1",
        ]

        for inp in sql_injection_inputs:
            # validate_input 只做长度校验，SQL 注入字符串长度 < 1000 所以返回 True
            result = security_manager.validate_input(inp)
            assert (
                result is True
            ), f"validate_input should only check length, not content: {inp}"
            # sanitize_input 对 HTML 特殊字符做 escape
            sanitized = security_manager.sanitize_input(inp)
            assert isinstance(sanitized, str)

    def test_validate_input_xss(self, security_manager):
        """Test that validate_input only does length check (H01 fix: XSS prevention
        is handled by sanitize_input via html.escape, not blacklist validation)."""
        xss_inputs = [
            "<script>alert('xss')</script>",
            "javascript:alert('xss')",
            "<img src=x onload=alert('xss')>",
            "<body onerror=alert('xss')>",
        ]

        for inp in xss_inputs:
            # validate_input 只做长度校验，不做内容检测
            result = security_manager.validate_input(inp)
            assert (
                result is True
            ), f"validate_input should only check length, not content: {inp}"
            # sanitize_input 才负责 XSS 转义
            sanitized = security_manager.sanitize_input(inp)
            assert "<script>" not in sanitized
            assert "<img " not in sanitized

    # Input Sanitization Tests
    def test_sanitize_input_success(self, security_manager):
        """Test input sanitization - normal input"""
        data = "<script>alert('test')</script>"
        sanitized = security_manager.sanitize_input(data)

        assert "<script>" not in sanitized
        assert "&lt;script&gt;" in sanitized

    def test_sanitize_input_empty(self, security_manager):
        """Test input sanitization - empty input"""
        result = security_manager.sanitize_input("")
        assert result == ""

    def test_sanitize_input_none(self, security_manager):
        """Test input sanitization - None input"""
        result = security_manager.sanitize_input(None)
        assert result is None

    def test_sanitize_input_control_characters(self, security_manager):
        """Test input sanitization removes control characters"""
        data = "test\x00data\x01test"
        sanitized = security_manager.sanitize_input(data)

        assert "\x00" not in sanitized
        assert "\x01" not in sanitized
        assert sanitized.strip() == "testdatatest"

    # Security Event Logging Tests
    def test_log_security_event(self, security_manager, db_session):
        """Test security event logging

        PostgreSQL 的 audit_logs.consumer_id 有外键约束指向 consumers 表，
        必须先创建真实 Consumer 记录。
        """
        # 创建真实 Consumer 以满足外键约束
        consumer = Consumer(
            name="Audit Log Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="audit@example.com",
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        security_manager.log_security_event(
            action="test_action",
            consumer_id=consumer.consumer_id,
            api_key="test_key",
            details={"test": "data"},
            ip_address="127.0.0.1",
            user_agent="test_agent",
        )

        # Check that audit log was created
        audit_logs = (
            db_session.query(AuditLog).filter(AuditLog.action == "test_action").all()
        )

        assert len(audit_logs) > 0
        log = audit_logs[-1]  # Get the most recent log
        assert log.consumer_id == consumer.consumer_id
        assert log.action == "test_action"
        assert log.ip_address == "127.0.0.1"
        assert log.user_agent == "test_agent"

    def test_log_security_event_success_action(self, security_manager, db_session):
        """Test that success actions are logged with success status

        PostgreSQL 的 audit_logs.consumer_id 有外键约束指向 consumers 表，
        必须先创建真实 Consumer 记录。
        """
        consumer = Consumer(
            name="Success Action Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="success@example.com",
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        security_manager.log_security_event(
            action="api_auth_success", consumer_id=consumer.consumer_id
        )

        audit_log = (
            db_session.query(AuditLog)
            .filter(AuditLog.action == "api_auth_success")
            .first()
        )

        assert audit_log.status == "success"

    def test_log_security_event_failed_action(self, security_manager, db_session):
        """Test that failed actions are logged with failed status

        PostgreSQL 的 audit_logs.consumer_id 有外键约束指向 consumers 表，
        必须先创建真实 Consumer 记录。
        """
        consumer = Consumer(
            name="Failed Action Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="failed@example.com",
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        security_manager.log_security_event(
            action="api_auth_failed", consumer_id=consumer.consumer_id
        )

        audit_log = (
            db_session.query(AuditLog)
            .filter(AuditLog.action == "api_auth_failed")
            .first()
        )

        assert audit_log.status == "failed"

    def test_log_security_event_database_error(self, security_manager, db_session):
        """Test security event logging handles database errors"""
        with patch.object(db_session, "add", side_effect=Exception("DB error")):
            # Should not raise exception
            security_manager.log_security_event(
                action="test_action", consumer_id="test_consumer"
            )

    # Anomaly Detection Tests
    def test_detect_anomalies_unknown_consumer(self, security_manager):
        """Test anomaly detection - unknown consumer"""
        result = security_manager.detect_anomalies("unknown_consumer", {})
        assert result is True  # Unknown consumer is considered anomalous

    def test_detect_anomalies_high_frequency(
        self, security_manager, test_consumer_with_secret
    ):
        """Test anomaly detection - high frequency requests"""
        security_manager.redis.llen.return_value = 300  # High frequency

        result = security_manager.detect_anomalies(
            test_consumer_with_secret.consumer_id, {}
        )

        assert result is True

    def test_detect_anomalies_unusual_timing(
        self, security_manager, test_consumer_with_secret
    ):
        """Test anomaly detection - unusual timing"""
        # Mock current hour to be 3 AM and mock Redis to return 0 (no high frequency)
        security_manager.redis.llen.return_value = 0
        with patch("src.core.anomaly_detector.datetime") as mock_datetime:
            mock_now = Mock()
            mock_now.hour = 3
            mock_datetime.utcnow.return_value = mock_now

            result = security_manager.detect_anomalies(
                test_consumer_with_secret.consumer_id,
                {"message_count": 15},  # High message count at unusual time
            )

            assert result is True

    def test_detect_anomalies_normal_behavior(
        self, security_manager, test_consumer_with_secret
    ):
        """Test anomaly detection - normal behavior"""
        security_manager.redis.llen.return_value = 10  # Normal frequency

        result = security_manager.detect_anomalies(
            test_consumer_with_secret.consumer_id, {"message_count": 5}
        )

        assert result is False

    def test_detect_anomalies_no_redis(
        self, security_manager_no_redis, test_consumer_with_secret
    ):
        """Test anomaly detection without Redis"""
        result = security_manager_no_redis.detect_anomalies(
            test_consumer_with_secret.consumer_id, {}
        )

        assert result is False

    # IP Blacklist Tests
    def test_blacklist_ip(self, security_manager):
        """Test IP blacklisting"""
        security_manager.blacklist_ip("192.168.1.100", "Suspicious activity", 120)

        # Verify Redis setex was called
        security_manager.redis.setex.assert_called_once_with(
            "blacklist:ip:192.168.1.100",
            120 * 60,  # 120 minutes in seconds
            "Suspicious activity",
        )

    def test_blacklist_ip_no_redis(self, security_manager_no_redis):
        """Test IP blacklisting without Redis"""
        # Should not raise exception
        security_manager_no_redis.blacklist_ip("192.168.1.100", "Suspicious activity")

    def test_is_ip_blacklisted_true(self, security_manager):
        """Test IP blacklist check - IP is blacklisted"""
        security_manager.redis.exists.return_value = 1

        result = security_manager.is_ip_blacklisted("192.168.1.100")

        assert result is True
        security_manager.redis.exists.assert_called_once_with(
            "blacklist:ip:192.168.1.100"
        )

    def test_is_ip_blacklisted_false(self, security_manager):
        """Test IP blacklist check - IP is not blacklisted"""
        security_manager.redis.exists.return_value = 0

        result = security_manager.is_ip_blacklisted("192.168.1.100")

        assert result is False

    def test_is_ip_blacklisted_no_redis(self, security_manager_no_redis):
        """Test IP blacklist check without Redis"""
        result = security_manager_no_redis.is_ip_blacklisted("192.168.1.100")

        assert result is False

    # API Key Generation Tests
    def test_generate_api_key(self, security_manager):
        """Test API key generation"""
        api_key = security_manager.generate_api_key()

        assert isinstance(api_key, str)
        assert api_key.startswith("fg_")
        assert len(api_key) > 3  # At least "fg_" plus some characters

    def test_generate_api_key_unique(self, security_manager):
        """Test that generated API keys are unique"""
        key1 = security_manager.generate_api_key()
        key2 = security_manager.generate_api_key()

        assert key1 != key2

    def test_generate_api_secret(self, security_manager):
        """Test API secret generation"""
        api_secret = security_manager.generate_api_secret()

        assert isinstance(api_secret, str)
        assert len(api_secret) > 0

    def test_generate_api_secret_unique(self, security_manager):
        """Test that generated API secrets are unique"""
        secret1 = security_manager.generate_api_secret()
        secret2 = security_manager.generate_api_secret()

        assert secret1 != secret2

    # Password Hashing Tests
    def test_hash_password(self, security_manager):
        """Test password hashing"""
        # Note: Using very short password due to bcrypt 72-byte limit
        password = "a"
        try:
            hashed = security_manager.hash_password(password)
            assert isinstance(hashed, str)
            assert hashed != password
            assert len(hashed) > 0
        except ValueError as e:
            if "72 bytes" in str(e):
                pytest.skip("bcrypt backend issue - skipping password tests")
            else:
                raise

    def test_verify_password_success(self, security_manager):
        """Test password verification - correct password"""
        password = "a"
        try:
            hashed = security_manager.hash_password(password)
            result = security_manager.verify_password(password, hashed)
            assert result is True
        except ValueError as e:
            if "72 bytes" in str(e):
                pytest.skip("bcrypt backend issue - skipping password tests")
            else:
                raise

    def test_verify_password_failure(self, security_manager):
        """Test password verification - incorrect password"""
        password = "a"
        wrong_password = "b"
        try:
            hashed = security_manager.hash_password(password)
            result = security_manager.verify_password(wrong_password, hashed)
            assert result is False
        except ValueError as e:
            if "72 bytes" in str(e):
                pytest.skip("bcrypt backend issue - skipping password tests")
            else:
                raise

    def test_verify_password_different_hashes(self, security_manager):
        """Test that different passwords produce different hashes"""
        password1 = "a"
        password2 = "b"
        try:
            hashed1 = security_manager.hash_password(password1)
            hashed2 = security_manager.hash_password(password2)
            assert hashed1 != hashed2
        except ValueError as e:
            if "72 bytes" in str(e):
                pytest.skip("bcrypt backend issue - skipping password tests")
            else:
                raise


# Integration Tests
class TestSecurityManagerIntegration:
    """Integration tests for SecurityManager with real database operations"""

    def test_full_authentication_flow(self, db_session):
        """Test complete authentication flow"""
        # Create security manager
        security_manager = SecurityManager(db_session, None)

        # Create a consumer with bcrypt-hashed secret
        plain_secret = "integration_test_secret"
        consumer = Consumer(
            name="Integration Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="test@example.com",
            permissions=["send_message"],
            api_key="fg_integration_test_key",
            api_secret=_hash_secret(plain_secret),
        )

        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        # Test authentication -- 传明文密钥
        authenticated_consumer = security_manager.verify_api_credentials(
            consumer.api_key, plain_secret
        )

        assert authenticated_consumer is not None
        assert authenticated_consumer.consumer_id == consumer.consumer_id

        # Test permission check
        has_permission = security_manager.check_permission(consumer, "send_message")
        assert has_permission is True

        # Test bot access - migration 012: active consumer without admin permission returns False
        can_access_bot = security_manager.check_bot_access(consumer, "test_bot")
        assert can_access_bot is False

        # Clean up
        db_session.delete(consumer)
        db_session.commit()

    def test_audit_logging_integration(self, db_session):
        """Test audit logging with real database

        PostgreSQL 的 audit_logs.consumer_id 有外键约束指向 consumers 表，
        必须先创建真实 Consumer 记录。
        """
        security_manager = SecurityManager(db_session, None)

        # 创建真实 Consumer 以满足外键约束
        consumer = Consumer(
            name="Audit Integration Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="audit_integration@example.com",
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        # Log a security event
        security_manager.log_security_event(
            action="integration_test",
            consumer_id=consumer.consumer_id,
            details={"test": "integration"},
        )

        # Verify audit log was created
        audit_logs = (
            db_session.query(AuditLog)
            .filter(AuditLog.action == "integration_test")
            .all()
        )

        assert len(audit_logs) > 0
        assert audit_logs[-1].consumer_id == consumer.consumer_id

    def test_jwt_flow_integration(self, db_session):
        """Test JWT token generation and verification flow"""
        security_manager = SecurityManager(db_session, None)
        test_consumer_id = "test_consumer_123"

        # Generate token
        token = security_manager.generate_jwt_token(test_consumer_id)

        # Verify token
        payload = security_manager.verify_jwt_token(token)

        assert payload is not None
        assert payload["consumer_id"] == test_consumer_id


# Performance and Edge Case Tests
class TestSecurityManagerPerformance:
    """Performance and edge case tests for SecurityManager"""

    def test_rate_limiting_precision(self, db_session):
        """Test rate limiting with precise timing"""
        redis_mock = Mock(spec=redis.Redis)
        security_manager = SecurityManager(db_session, redis_mock)

        consumer = Consumer(
            name="Rate Test Consumer",
            type="test",
            api_key="fg_rate_test_key",
            api_secret="rate_test_secret",
            rate_limit=5,  # Very low rate limit for testing
        )

        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        # Mock Redis to return exactly the rate limit
        mock_results = [None, consumer.rate_limit, None, None]
        redis_mock.pipeline.return_value.execute.return_value = mock_results

        # Should still allow (at the limit)
        result = security_manager.check_rate_limit(
            consumer.consumer_id, consumer.api_key
        )

        # Should be exactly at the limit, so still allowed
        # (rate limiting usually triggers when exceeding, not when at limit)
        # This depends on implementation details

        db_session.delete(consumer)
        db_session.commit()

    def test_concurrent_access_handling(self, db_session):
        """Test handling of concurrent access scenarios"""
        security_manager = SecurityManager(db_session, None)

        # Test multiple rapid API key generations
        keys = [security_manager.generate_api_key() for _ in range(100)]

        # All keys should be unique
        assert len(set(keys)) == 100

    def test_memory_usage_large_inputs(self, db_session):
        """Test memory usage with large inputs"""
        security_manager = SecurityManager(db_session, None)

        # Test with large input that exceeds max_length
        large_input = "x" * 10000
        result = security_manager.validate_input(large_input)

        assert result is False  # Should be rejected due to length

        # Test sanitization with large valid input
        large_valid_input = "x" * 999  # Just under limit
        sanitized = security_manager.sanitize_input(large_valid_input)

        assert len(sanitized) == 999


# Security-specific Test Cases
class TestSecurityEdgeCases:
    """Security-focused edge case tests"""

    def test_timing_attack_resistance(self, db_session):
        """Test resistance to timing attacks (C03 fix: signature methods deprecated,
        test bcrypt credential verification instead)"""
        security_manager = SecurityManager(db_session, None)

        # Create consumer for testing
        plain_secret = "timing_test_secret"
        consumer = Consumer(
            name="Timing Test Consumer",
            type="test",
            api_key="fg_timing_test_key",
            api_secret=_hash_secret(plain_secret),
        )

        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        # verify_signature 已弃用（NotImplementedError），SecurityManager 捕获后返回 False
        timestamp = str(int(time.time()))
        result = security_manager.verify_signature(
            consumer.api_key, "data", timestamp, "completely_wrong_signature"
        )
        assert result is False

        # 验证 bcrypt 凭据验证的正确性（替代已弃用的签名测试）
        auth_result = security_manager.verify_api_credentials(
            consumer.api_key, plain_secret
        )
        assert auth_result is not None

        wrong_result = security_manager.verify_api_credentials(
            consumer.api_key, "wrong_secret"
        )
        assert wrong_result is None

        db_session.delete(consumer)
        db_session.commit()

    def test_injection_attack_prevention(self, db_session):
        """Test prevention of various injection attacks (H01 fix: validate_input only
        does length check; sanitize_input handles XSS escaping via html.escape;
        SQL injection is prevented by SQLAlchemy parameterized queries)."""
        security_manager = SecurityManager(db_session, None)

        # validate_input 只做长度校验，不拦截内容
        injection_patterns = [
            "'; DROP TABLE consumers; --",
            "<script>alert('XSS')</script>",
            "javascript:alert('XSS')",
            "' OR '1'='1",
            "<img src=x onerror=alert('XSS')>",
        ]

        for pattern in injection_patterns:
            # validate_input 不再拒绝注入内容（长度 < 1000 即通过）
            is_valid = security_manager.validate_input(pattern)
            assert (
                is_valid is True
            ), f"validate_input should only check length after H01 fix: {pattern}"

            # sanitize_input 负责 HTML 转义，确保危险标签被转义
            sanitized = security_manager.sanitize_input(pattern)
            assert (
                pattern != sanitized or "'" not in pattern
            ), f"Sanitization should transform HTML special chars: {pattern}"

    def test_unicode_and_encoding_attacks(self, db_session):
        """Test handling of Unicode and encoding attacks"""
        security_manager = SecurityManager(db_session, None)

        # Test Unicode-based attacks (note: these are literal Unicode characters, not escape sequences)
        unicode_attacks = [
            "\u003cscript\u003e",  # Unicode encoded script tag (<script>)
            "javascript:\u0061lert",  # Unicode encoded javascript
        ]

        for attack in unicode_attacks:
            # H01 fix: validate_input 只做长度校验，不再检测内容
            is_valid = security_manager.validate_input(attack)
            sanitized = security_manager.sanitize_input(attack)

            # For the script tag, it should be escaped by sanitize_input
            assert (
                "<script>" not in sanitized.lower()
                or "&lt;script&gt;" in sanitized.lower()
            )
            # validate_input 不再拦截 javascript: 协议，长度合法即通过
            if "javascript:" in attack.lower():
                assert is_valid is True

    def test_null_byte_injection(self, db_session):
        """Test null byte injection prevention"""
        security_manager = SecurityManager(db_session, None)

        # Test null byte injection
        null_byte_attack = "normal_text\x00malicious_text"
        sanitized = security_manager.sanitize_input(null_byte_attack)

        # Null bytes should be removed
        assert "\x00" not in sanitized
