"""
Comprehensive tests for all data models (Consumer, Message, Notification, AuditLog)

This test file covers:
- Model creation and initialization
- Data validation and constraints
- State transitions and business logic
- Relationship operations
- Security features (API key/secret validation, signatures)
- CRUD operations
"""

from datetime import datetime
from unittest.mock import patch

import pytest
from sqlalchemy.exc import IntegrityError

from src.core.masking import mask_api_key
from src.models.audit_log import AuditLog
from src.models.consumer import Consumer
from src.models.notification import Notification
from src.models.sent_message import SentMessage


class TestConsumerModel:
    """Test suite for Consumer model"""

    def test_consumer_creation_with_minimal_data(self, db_session):
        """Test creating a consumer with minimal required data"""
        consumer = Consumer(name="Test Consumer", type="test")
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.id is not None
        assert consumer.name == "Test Consumer"
        assert consumer.type == "test"
        assert consumer.status == "active"  # default value
        assert consumer.consumer_id.startswith("cons_")
        assert consumer.api_key.startswith("fg_")
        assert len(consumer.api_secret) > 50  # URL-safe token
        assert consumer.permissions == []
        assert consumer.rate_limit == 100
        assert consumer.consumer_metadata == {}
        assert consumer.created_at is not None

    def test_consumer_creation_with_full_data(self, db_session):
        """Test creating a consumer with all data fields"""
        consumer_data = {
            "name": "Full Test Consumer",
            "type": "skill_radar",
            "description": "A comprehensive test consumer",
            "owner_name": "Test Owner",
            "owner_email": "test@example.com",
            "webhook_url": "https://example.com/webhook",
            "permissions": ["send_message", "read_history"],
            "rate_limit": 200,
            "consumer_metadata": {"env": "test", "version": "1.0"},
            "created_by": "test_user",
        }

        consumer = Consumer(**consumer_data)
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.name == "Full Test Consumer"
        assert consumer.type == "skill_radar"
        assert consumer.description == "A comprehensive test consumer"
        assert consumer.owner_name == "Test Owner"
        assert consumer.owner_email == "test@example.com"
        assert consumer.webhook_url == "https://example.com/webhook"
        assert consumer.permissions == ["send_message", "read_history"]
        assert consumer.rate_limit == 200
        assert consumer.consumer_metadata == {"env": "test", "version": "1.0"}
        assert consumer.created_by == "test_user"

    def test_consumer_id_generation(self):
        """Test automatic consumer_id generation"""
        consumer1 = Consumer(name="Test 1", type="test")
        consumer2 = Consumer(name="Test 2", type="test")

        # Should generate unique IDs
        assert consumer1.consumer_id != consumer2.consumer_id
        assert consumer1.consumer_id.startswith("cons_")
        assert consumer2.consumer_id.startswith("cons_")

        # Should be 21 characters long (cons_ + 16 hex chars)
        assert len(consumer1.consumer_id) == 21

    def test_api_key_generation(self):
        """Test automatic API key generation"""
        consumer1 = Consumer(name="Test 1", type="test")
        consumer2 = Consumer(name="Test 2", type="test")

        # Should generate unique API keys
        assert consumer1.api_key != consumer2.api_key
        assert consumer1.api_key.startswith("fg_")
        assert consumer2.api_key.startswith("fg_")

        # Should be 35 characters long (fg_ + 32 alphanumeric chars)
        assert len(consumer1.api_key) == 35

    def test_api_secret_generation(self):
        """Test automatic API secret generation"""
        consumer1 = Consumer(name="Test 1", type="test")
        consumer2 = Consumer(name="Test 2", type="test")

        # Should generate unique API secrets
        assert consumer1.api_secret != consumer2.api_secret

        # Should be URL-safe and reasonably long
        assert len(consumer1.api_secret) > 50

    def test_api_key_verification(self, db_session):
        """Test API key verification"""
        consumer = Consumer(name="Test Consumer", type="test")
        db_session.add(consumer)
        db_session.commit()

        # Should verify correct API key
        assert consumer.verify_api_key(consumer.api_key) is True

        # Should reject incorrect API key
        assert consumer.verify_api_key("wrong_key") is False
        assert consumer.verify_api_key("") is False
        assert consumer.verify_api_key("fg_invalid") is False

    def test_api_secret_verification(self, db_session):
        """Test API secret verification (C03: bcrypt hashed)"""
        consumer = Consumer(name="Test Consumer", type="test")
        # C03: api_secret 现在是 bcrypt 哈希，明文只在 _plain_api_secret 临时持有
        plain_secret = consumer._plain_api_secret
        db_session.add(consumer)
        db_session.commit()

        # Should verify correct API secret (使用明文验证)
        assert consumer.verify_api_secret(plain_secret) is True

        # Should reject incorrect API secret
        assert consumer.verify_api_secret("wrong_secret") is False
        assert consumer.verify_api_secret("") is False

    def test_signature_generation_and_verification(self, db_session):
        """Test signature generation and verification (C03: deprecated after bcrypt migration)"""
        consumer = Consumer(name="Test Consumer", type="test")
        db_session.add(consumer)
        db_session.commit()

        data = "test_data"
        timestamp = "1234567890"

        # C03: generate_signature / verify_signature 已废弃，应抛出 NotImplementedError
        with pytest.raises(NotImplementedError):
            consumer.generate_signature(data, timestamp)

        with pytest.raises(NotImplementedError):
            consumer.verify_signature(data, timestamp, "any_signature")

    def test_permission_checking(self, db_session):
        """Test permission checking"""
        consumer = Consumer(
            name="Test Consumer",
            type="test",
            permissions=["send_message", "read_history"],
        )
        db_session.add(consumer)
        db_session.commit()

        # Should have specified permissions
        assert consumer.has_permission("send_message") is True
        assert consumer.has_permission("read_history") is True

        # Should not have unspecified permissions
        assert consumer.has_permission("delete_message") is False
        assert consumer.has_permission("admin_access") is False

    def test_bot_access_checking_removed(self, db_session):
        """Test that bot access checking has been removed (migration 012)"""
        consumer = Consumer(name="Test Consumer", type="test")
        db_session.add(consumer)
        db_session.commit()

        # Migration 012: allowed_bots field removed from Consumer model
        # Bot access is now controlled through Bot.owner_consumer_id
        # This test verifies the old field doesn't exist
        assert not hasattr(consumer, "allowed_bots")

    def test_status_transitions(self, db_session):
        """Test consumer status transitions"""
        consumer = Consumer(name="Test Consumer", type="test")
        db_session.add(consumer)
        db_session.commit()

        # Initial status should be active
        assert consumer.status == "active"

        # Test suspend
        consumer.suspend()
        assert consumer.status == "suspended"

        # Test activate (from suspended)
        consumer.activate()
        assert consumer.status == "active"

        # Test deactivate
        consumer.deactivate()
        assert consumer.status == "inactive"

        # Test activate (from inactive)
        consumer.activate()
        assert consumer.status == "active"

    def test_last_accessed_update(self, db_session):
        """Test updating last accessed time"""
        consumer = Consumer(name="Test Consumer", type="test")
        db_session.add(consumer)
        db_session.commit()

        # Initially should be None
        assert consumer.last_accessed_at is None

        # Update last accessed
        consumer.update_last_accessed()
        db_session.commit()

        # Should now have a timestamp
        assert consumer.last_accessed_at is not None

    def test_to_dict_serialization(self, db_session):
        """Test consumer serialization to dictionary (H02: api_key masked)"""
        consumer = Consumer(
            name="Test Consumer",
            type="test",
            description="Test description",
            owner_name="Test Owner",
            owner_email="test@example.com",
            webhook_url="https://example.com/webhook",
            permissions=["send_message"],
            rate_limit=150,
            consumer_metadata={"env": "test"},
        )
        db_session.add(consumer)
        db_session.commit()

        consumer_dict = consumer.to_dict()

        # Check all fields are present
        assert consumer_dict["consumer_id"] == consumer.consumer_id
        assert consumer_dict["name"] == "Test Consumer"
        assert consumer_dict["description"] == "Test description"
        assert consumer_dict["type"] == "test"
        assert consumer_dict["status"] == "active"
        # H02: api_key 现在默认脱敏
        assert consumer_dict["api_key"] == mask_api_key(consumer.api_key)
        assert consumer_dict["api_key"].endswith("***")
        assert consumer_dict["webhook_url"] == "https://example.com/webhook"
        assert consumer_dict["owner_name"] == "Test Owner"
        assert consumer_dict["owner_email"] == "test@example.com"
        assert consumer_dict["permissions"] == ["send_message"]
        assert consumer_dict["rate_limit"] == 150
        assert consumer_dict["metadata"] == {"env": "test"}

        # Check datetime fields are properly formatted
        assert isinstance(consumer_dict["created_at"], str)
        assert consumer_dict["updated_at"] is None or isinstance(
            consumer_dict["updated_at"], str
        )
        assert consumer_dict["last_accessed_at"] is None or isinstance(
            consumer_dict["last_accessed_at"], str
        )

    def test_unique_constraints(self, db_session):
        """Test unique constraints on consumer fields"""
        consumer1 = Consumer(name="Test Consumer 1", type="test")
        db_session.add(consumer1)
        db_session.commit()

        # 保存值，因为 rollback 后 consumer1 实例会失效
        saved_consumer_id = consumer1.consumer_id
        consumer1.api_key

        # Try to create consumer with same consumer_id (should fail)
        consumer2 = Consumer(
            name="Test Consumer 2",
            type="test",
            consumer_id=saved_consumer_id,  # Same consumer_id
        )
        db_session.add(consumer2)

        with pytest.raises(IntegrityError):
            db_session.commit()

        db_session.rollback()

        # rollback 后 consumer1 也被回滚了，需要重新插入以测试 api_key 唯一约束
        consumer1_reinsert = Consumer(name="Test Consumer 1 Re", type="test")
        db_session.add(consumer1_reinsert)
        db_session.commit()
        reinserted_api_key = consumer1_reinsert.api_key

        # Try to create consumer with same API key (should fail)
        consumer3 = Consumer(
            name="Test Consumer 3",
            type="test",
            api_key=reinserted_api_key,  # Same API key
        )
        db_session.add(consumer3)

        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_repr_method(self, db_session):
        """Test the __repr__ method"""
        consumer = Consumer(name="Test Consumer", type="test", status="active")
        db_session.add(consumer)
        db_session.commit()

        repr_str = repr(consumer)
        assert "<Consumer" in repr_str
        assert "id=" in repr_str
        assert "name='Test Consumer'" in repr_str
        assert "type='test'" in repr_str
        assert "status='active'" in repr_str


class TestMessageModel:
    """Test suite for Message model"""

    def test_message_creation_with_minimal_data(self, db_session, test_consumer):
        """Test creating a message with minimal required data"""
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Hello World"},
        )
        db_session.add(message)
        db_session.commit()
        db_session.refresh(message)

        assert message.id is not None
        assert message.consumer_id == test_consumer.consumer_id
        assert message.bot_id == "test_bot"
        assert message.message_type == "text"
        assert message.content == {"text": "Hello World"}
        assert message.status == "pending"  # default value
        assert message.retry_count == 0
        assert message.max_retries == 3
        assert message.message_id.startswith("msg_")
        assert message.created_at is not None

    def test_message_creation_with_full_data(self, db_session, test_consumer):
        """Test creating a message with all data fields (M14: SentMessage fields)"""
        message_data = {
            "consumer_id": test_consumer.consumer_id,
            "bot_id": "test_bot",
            "message_type": "card",
            "content": {"card": {"title": "Test Card"}},
            "raw_content": '{"card": {"title": "Test Card"}}',
            "sender_id": "user123",
            "target_chat_id": "chat456",
            "target_thread_id": "thread789",
            "status": "sent",
            "retry_count": 1,
            "max_retries": 5,
            "error_message": "Previous error",
            "ip_address": "192.168.1.1",
            "user_agent": "TestAgent/1.0",
            "request_id": "req123",
        }

        message = SentMessage(**message_data)
        db_session.add(message)
        db_session.commit()
        db_session.refresh(message)

        assert message.consumer_id == test_consumer.consumer_id
        assert message.bot_id == "test_bot"
        assert message.message_type == "card"
        assert message.content == {"card": {"title": "Test Card"}}
        assert message.raw_content == '{"card": {"title": "Test Card"}}'
        assert message.sender_id == "user123"
        assert message.target_chat_id == "chat456"
        assert message.target_thread_id == "thread789"
        assert message.status == "sent"
        assert message.retry_count == 1
        assert message.max_retries == 5
        assert message.error_message == "Previous error"
        assert message.ip_address == "192.168.1.1"
        assert message.user_agent == "TestAgent/1.0"
        assert message.request_id == "req123"

    def test_message_id_generation(self):
        """Test automatic message_id generation"""
        message1 = SentMessage(
            consumer_id="test_consumer",
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
        )
        message2 = SentMessage(
            consumer_id="test_consumer",
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
        )

        # Should generate unique IDs
        assert message1.message_id != message2.message_id
        assert message1.message_id.startswith("msg_")
        assert message2.message_id.startswith("msg_")

    def test_message_status_transitions(self, db_session, test_consumer):
        """Test message status transitions (M14: SentMessage - no delivered state)"""
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test message"},
        )
        db_session.add(message)
        db_session.commit()

        # Initial status should be pending
        assert message.status == "pending"
        assert message.sent_at is None

        # Test mark as sent
        with patch("src.models.sent_message.datetime") as mock_datetime:
            mock_datetime.utcnow.return_value = datetime(2023, 1, 1, 12, 0, 0)
            message.mark_as_sent()

        assert message.status == "sent"
        assert message.sent_at == datetime(2023, 1, 1, 12, 0, 0)

        # Test mark as failed
        message.mark_as_failed("Network error")
        assert message.status == "failed"
        assert message.error_message == "Network error"

    def test_retry_logic(self, db_session, test_consumer):
        """Test message retry logic (M14: SentMessage - pending instead of retrying)"""
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test message"},
            status="failed",
            retry_count=0,
            max_retries=3,
        )
        db_session.add(message)
        db_session.commit()

        # Should be able to retry when under max retries
        assert message.can_retry() is True

        # Increment retry count
        message.increment_retry()
        assert message.retry_count == 1
        assert message.status == "pending"  # M14: SentMessage 用 pending 而非 retrying
        assert message.can_retry() is False  # pending 状态不可 retry

        # Mark as failed again to allow retry
        message.mark_as_failed("error")
        assert message.can_retry() is True

        # Increment to max retries
        message.increment_retry()  # retry_count = 2, status = pending
        message.mark_as_failed("error")
        message.increment_retry()  # retry_count = 3, status = failed (>= max_retries)
        assert message.retry_count == 3
        assert message.status == "failed"  # Should be marked as failed
        assert message.can_retry() is False

    def test_can_retry_edge_cases(self, db_session, test_consumer):
        """Test can_retry method edge cases (M14: SentMessage only retries on 'failed')"""
        # Test with pending status (should not be able to retry)
        message_pending = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
            status="pending",
            retry_count=0,
            max_retries=3,
        )
        assert message_pending.can_retry() is False

        # Test with sent status (should not be able to retry)
        message_sent = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
            status="sent",
            retry_count=0,
            max_retries=3,
        )
        assert message_sent.can_retry() is False

        # Test with failed status and under max retries (should be able to retry)
        message_failed = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
            status="failed",
            retry_count=1,
            max_retries=3,
        )
        assert message_failed.can_retry() is True

    def test_to_dict_serialization(self, db_session, test_consumer):
        """Test message serialization to dictionary"""
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Hello World"},
            status="sent",
            retry_count=1,
            max_retries=5,
            error_message="Previous error",
        )
        db_session.add(message)
        db_session.commit()

        message_dict = message.to_dict()

        assert message_dict["message_id"] == message.message_id
        assert message_dict["consumer_id"] == test_consumer.consumer_id
        assert message_dict["bot_id"] == "test_bot"
        assert message_dict["message_type"] == "text"
        assert message_dict["content"] == {"text": "Hello World"}
        assert message_dict["status"] == "sent"
        assert message_dict["retry_count"] == 1
        assert message_dict["max_retries"] == 5
        assert message_dict["error_message"] == "Previous error"

        # Check datetime fields (M14: SentMessage 没有 delivered_at)
        assert isinstance(message_dict["created_at"], str)
        assert message_dict["sent_at"] is None or isinstance(
            message_dict["sent_at"], str
        )

    def test_repr_method(self, db_session, test_consumer):
        """Test the __repr__ method"""
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
            status="pending",
        )
        db_session.add(message)
        db_session.commit()

        repr_str = repr(message)
        assert "<SentMessage" in repr_str
        assert "id=" in repr_str
        assert "message_id=" in repr_str
        assert "status='pending'" in repr_str

    def test_relationship_with_consumer(self, db_session, test_consumer):
        """Test relationship between Message and Consumer (M14: sent_messages)"""
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test message"},
        )
        db_session.add(message)
        db_session.commit()

        # Test message -> consumer relationship
        assert message.consumer is not None
        assert message.consumer.consumer_id == test_consumer.consumer_id
        assert message.consumer.name == test_consumer.name

        # Test consumer -> sent_messages relationship (M14: messages → sent_messages)
        assert len(test_consumer.sent_messages) >= 1
        assert message in test_consumer.sent_messages


class TestNotificationModel:
    """Test suite for Notification model"""

    def test_notification_creation_with_minimal_data(self, db_session, test_consumer):
        """Test creating a notification with minimal required data"""
        notification = Notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="api_change",
            title="API Update",
            content="The API has been updated",
        )
        db_session.add(notification)
        db_session.commit()
        db_session.refresh(notification)

        assert notification.id is not None
        assert notification.consumer_id == test_consumer.consumer_id
        assert notification.notification_type == "api_change"
        assert notification.title == "API Update"
        assert notification.content == "The API has been updated"
        assert notification.severity == "info"  # default value
        assert notification.status == "pending"  # default value
        assert notification.email_sent is False
        assert notification.webhook_sent is False
        assert notification.in_app_sent is True
        assert notification.notification_id.startswith("notif_")
        assert notification.created_at is not None

    def test_notification_creation_with_full_data(self, db_session, test_consumer):
        """Test creating a notification with all data fields"""
        notification_data = {
            "consumer_id": test_consumer.consumer_id,
            "notification_type": "security_alert",
            "title": "Security Alert",
            "content": "Suspicious activity detected",
            "severity": "critical",
            "status": "sent",
            "email_sent": True,
            "webhook_sent": True,
            "in_app_sent": True,
        }

        notification = Notification(**notification_data)
        db_session.add(notification)
        db_session.commit()
        db_session.refresh(notification)

        assert notification.consumer_id == test_consumer.consumer_id
        assert notification.notification_type == "security_alert"
        assert notification.title == "Security Alert"
        assert notification.content == "Suspicious activity detected"
        assert notification.severity == "critical"
        assert notification.status == "sent"
        assert notification.email_sent is True
        assert notification.webhook_sent is True
        assert notification.in_app_sent is True

    def test_notification_id_generation(self):
        """Test automatic notification_id generation"""
        notification1 = Notification(
            consumer_id="test_consumer",
            notification_type="test",
            title="Test 1",
            content="Test content",
        )
        notification2 = Notification(
            consumer_id="test_consumer",
            notification_type="test",
            title="Test 2",
            content="Test content",
        )

        # Should generate unique IDs
        assert notification1.notification_id != notification2.notification_id
        assert notification1.notification_id.startswith("notif_")
        assert notification2.notification_id.startswith("notif_")

    def test_notification_status_transitions(self, db_session, test_consumer):
        """Test notification status transitions"""
        notification = Notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="api_change",
            title="API Update",
            content="The API has been updated",
        )
        db_session.add(notification)
        db_session.commit()

        # Initial status should be pending
        assert notification.status == "pending"
        assert notification.sent_at is None
        assert notification.read_at is None

        # Test mark as sent (M14: datetime 在 notification 模块中)
        with patch("src.models.notification.datetime") as mock_datetime:
            mock_datetime.utcnow.return_value = datetime(2023, 1, 1, 12, 0, 0)
            notification.mark_as_sent()

        assert notification.status == "sent"
        assert notification.sent_at == datetime(2023, 1, 1, 12, 0, 0)

        # Test mark as read
        with patch("src.models.notification.datetime") as mock_datetime:
            mock_datetime.utcnow.return_value = datetime(2023, 1, 1, 12, 1, 0)
            notification.mark_as_read()

        assert notification.status == "read"
        assert notification.read_at == datetime(2023, 1, 1, 12, 1, 0)

        # Test mark as failed
        notification.mark_as_failed()
        assert notification.status == "failed"

    def test_to_dict_serialization(self, db_session, test_consumer):
        """Test notification serialization to dictionary"""
        notification = Notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="security_alert",
            title="Security Alert",
            content="Suspicious activity detected",
            severity="critical",
            status="sent",
        )
        db_session.add(notification)
        db_session.commit()

        notification_dict = notification.to_dict()

        assert notification_dict["notification_id"] == notification.notification_id
        assert notification_dict["consumer_id"] == test_consumer.consumer_id
        assert notification_dict["notification_type"] == "security_alert"
        assert notification_dict["title"] == "Security Alert"
        assert notification_dict["content"] == "Suspicious activity detected"
        assert notification_dict["severity"] == "critical"
        assert notification_dict["status"] == "sent"

        # Check datetime fields
        assert isinstance(notification_dict["created_at"], str)
        assert notification_dict["sent_at"] is None or isinstance(
            notification_dict["sent_at"], str
        )
        assert notification_dict["read_at"] is None or isinstance(
            notification_dict["read_at"], str
        )

    def test_repr_method(self, db_session, test_consumer):
        """Test the __repr__ method"""
        notification = Notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="api_change",
            title="API Update",
            content="Test content",
            severity="info",
        )
        db_session.add(notification)
        db_session.commit()

        repr_str = repr(notification)
        assert "<Notification" in repr_str
        assert "id=" in repr_str
        assert "notification_id=" in repr_str
        assert "severity='info'" in repr_str

    def test_relationship_with_consumer(self, db_session, test_consumer):
        """Test relationship between Notification and Consumer"""
        notification = Notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="api_change",
            title="API Update",
            content="Test notification",
        )
        db_session.add(notification)
        db_session.commit()

        # Test notification -> consumer relationship
        assert notification.consumer is not None
        assert notification.consumer.consumer_id == test_consumer.consumer_id
        assert notification.consumer.name == test_consumer.name

        # Test consumer -> notifications relationship
        assert len(test_consumer.notifications) >= 1
        assert notification in test_consumer.notifications


class TestAuditLogModel:
    """Test suite for AuditLog model"""

    def test_audit_log_creation_with_minimal_data(self, db_session, test_consumer):
        """Test creating an audit log with minimal required data"""
        audit_log = AuditLog(
            consumer_id=test_consumer.consumer_id,
            action="api_access",
            resource_type="message",
            resource_id="msg123",
        )
        db_session.add(audit_log)
        db_session.commit()
        db_session.refresh(audit_log)

        assert audit_log.id is not None
        assert audit_log.consumer_id == test_consumer.consumer_id
        assert audit_log.action == "api_access"
        assert audit_log.resource_type == "message"
        assert audit_log.resource_id == "msg123"
        assert audit_log.status == "success"  # default value
        assert audit_log.log_id.startswith("audit_")
        assert audit_log.created_at is not None

    def test_audit_log_creation_with_full_data(self, db_session, test_consumer):
        """Test creating an audit log with all data fields"""
        audit_log_data = {
            "consumer_id": test_consumer.consumer_id,
            "action": "consumer_updated",
            "resource_type": "consumer",
            "resource_id": test_consumer.consumer_id,
            "action_details": {"field": "name", "operation": "update"},
            "old_values": {"name": "Old Name"},
            "new_values": {"name": "New Name"},
            "ip_address": "192.168.1.100",
            "user_agent": "TestClient/1.0",
            "request_id": "req123",
            "session_id": "session456",
            "status": "success",
            "error_message": None,
        }

        audit_log = AuditLog(**audit_log_data)
        db_session.add(audit_log)
        db_session.commit()
        db_session.refresh(audit_log)

        assert audit_log.consumer_id == test_consumer.consumer_id
        assert audit_log.action == "consumer_updated"
        assert audit_log.resource_type == "consumer"
        assert audit_log.resource_id == test_consumer.consumer_id
        assert audit_log.action_details == {"field": "name", "operation": "update"}
        assert audit_log.old_values == {"name": "Old Name"}
        assert audit_log.new_values == {"name": "New Name"}
        assert audit_log.ip_address == "192.168.1.100"
        assert audit_log.user_agent == "TestClient/1.0"
        assert audit_log.request_id == "req123"
        assert audit_log.session_id == "session456"
        assert audit_log.status == "success"
        assert audit_log.error_message is None

    def test_audit_log_id_generation(self):
        """Test automatic log_id generation"""
        audit_log1 = AuditLog(
            consumer_id="test_consumer",
            action="test_action",
            resource_type="test",
            resource_id="test123",
        )
        audit_log2 = AuditLog(
            consumer_id="test_consumer",
            action="test_action",
            resource_type="test",
            resource_id="test456",
        )

        # Should generate unique IDs
        assert audit_log1.log_id != audit_log2.log_id
        assert audit_log1.log_id.startswith("audit_")
        assert audit_log2.log_id.startswith("audit_")

    def test_to_dict_serialization(self, db_session, test_consumer):
        """Test audit log serialization to dictionary"""
        audit_log = AuditLog(
            consumer_id=test_consumer.consumer_id,
            action="consumer_created",
            resource_type="consumer",
            resource_id=test_consumer.consumer_id,
            action_details={"source": "api"},
            old_values=None,
            new_values={"name": "Test Consumer"},
            ip_address="192.168.1.1",
            user_agent="TestClient/1.0",
            request_id="req123",
            session_id="session456",
            status="success",
            error_message=None,
        )
        db_session.add(audit_log)
        db_session.commit()

        audit_log_dict = audit_log.to_dict()

        assert audit_log_dict["log_id"] == audit_log.log_id
        assert audit_log_dict["consumer_id"] == test_consumer.consumer_id
        assert audit_log_dict["action"] == "consumer_created"
        assert audit_log_dict["resource_type"] == "consumer"
        assert audit_log_dict["resource_id"] == test_consumer.consumer_id
        assert audit_log_dict["action_details"] == {"source": "api"}
        assert audit_log_dict["old_values"] is None
        assert audit_log_dict["new_values"] == {"name": "Test Consumer"}
        assert audit_log_dict["ip_address"] == "192.168.1.1"
        assert audit_log_dict["user_agent"] == "TestClient/1.0"
        assert audit_log_dict["request_id"] == "req123"
        assert audit_log_dict["session_id"] == "session456"
        assert audit_log_dict["status"] == "success"
        assert audit_log_dict["error_message"] is None
        assert isinstance(audit_log_dict["created_at"], str)

    def test_repr_method(self, db_session, test_consumer):
        """Test the __repr__ method"""
        audit_log = AuditLog(
            consumer_id=test_consumer.consumer_id,
            action="api_access",
            resource_type="message",
            resource_id="msg123",
            status="success",
        )
        db_session.add(audit_log)
        db_session.commit()

        repr_str = repr(audit_log)
        assert "<AuditLog" in repr_str
        assert "id=" in repr_str
        assert "log_id=" in repr_str
        assert "action='api_access'" in repr_str
        assert "status='success'" in repr_str

    def test_relationship_with_consumer(self, db_session, test_consumer):
        """Test relationship between AuditLog and Consumer"""
        audit_log = AuditLog(
            consumer_id=test_consumer.consumer_id,
            action="api_access",
            resource_type="message",
            resource_id="msg123",
        )
        db_session.add(audit_log)
        db_session.commit()

        # Test audit_log -> consumer relationship
        assert audit_log.consumer is not None
        assert audit_log.consumer.consumer_id == test_consumer.consumer_id
        assert audit_log.consumer.name == test_consumer.name

        # Test consumer -> audit_logs relationship
        assert len(test_consumer.audit_logs) >= 1
        assert audit_log in test_consumer.audit_logs

    def test_audit_log_without_consumer(self, db_session):
        """Test audit log creation without consumer (system-level audit)"""
        audit_log = AuditLog(
            consumer_id=None,  # System-level audit
            action="system_startup",
            resource_type="system",
            resource_id="system",
        )
        db_session.add(audit_log)
        db_session.commit()

        assert audit_log.consumer_id is None
        assert audit_log.action == "system_startup"
        assert audit_log.resource_type == "system"
        assert audit_log.resource_id == "system"


class TestModelRelationships:
    """Test suite for model relationships"""

    def test_consumer_messages_relationship(self, db_session, test_consumer):
        """Test one-to-many relationship between Consumer and Messages (M14: sent_messages)"""
        # Create multiple messages for the same consumer
        messages = []
        for i in range(3):
            message = SentMessage(
                consumer_id=test_consumer.consumer_id,
                bot_id=f"bot{i}",
                message_type="text",
                content={"text": f"Message {i}"},
            )
            db_session.add(message)
            messages.append(message)

        db_session.commit()

        # Test consumer -> sent_messages relationship (M14: messages → sent_messages)
        assert len(test_consumer.sent_messages) == 3
        for message in messages:
            assert message in test_consumer.sent_messages

        # Test message -> consumer relationship
        for message in messages:
            assert message.consumer.consumer_id == test_consumer.consumer_id

    def test_consumer_notifications_relationship(self, db_session, test_consumer):
        """Test one-to-many relationship between Consumer and Notifications"""
        # Create multiple notifications for the same consumer
        notifications = []
        for i in range(2):
            notification = Notification(
                consumer_id=test_consumer.consumer_id,
                notification_type="api_change",
                title=f"Update {i}",
                content=f"Content {i}",
            )
            db_session.add(notification)
            notifications.append(notification)

        db_session.commit()

        # Test consumer -> notifications relationship
        assert len(test_consumer.notifications) == 2
        for notification in notifications:
            assert notification in test_consumer.notifications

        # Test notification -> consumer relationship
        for notification in notifications:
            assert notification.consumer.consumer_id == test_consumer.consumer_id

    def test_consumer_audit_logs_relationship(self, db_session, test_consumer):
        """Test one-to-many relationship between Consumer and AuditLogs"""
        # Create multiple audit logs for the same consumer
        audit_logs = []
        for i in range(2):
            audit_log = AuditLog(
                consumer_id=test_consumer.consumer_id,
                action=f"action_{i}",
                resource_type="message",
                resource_id=f"msg_{i}",
            )
            db_session.add(audit_log)
            audit_logs.append(audit_log)

        db_session.commit()

        # Test consumer -> audit_logs relationship
        assert len(test_consumer.audit_logs) == 2
        for audit_log in audit_logs:
            assert audit_log in test_consumer.audit_logs

        # Test audit_log -> consumer relationship
        for audit_log in audit_logs:
            assert audit_log.consumer.consumer_id == test_consumer.consumer_id


class TestModelConstraintsAndValidation:
    """Test suite for model constraints and validation"""

    def test_consumer_required_fields(self, db_session):
        """Test that required fields for Consumer are enforced"""
        # Test missing name
        consumer_no_name = Consumer(type="test")
        db_session.add(consumer_no_name)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing type
        consumer_no_type = Consumer(name="Test")
        db_session.add(consumer_no_type)

        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_message_required_fields(self, db_session, test_consumer):
        """Test that required fields for Message are enforced"""
        # 保存 consumer_id，因为 rollback 后 test_consumer 实例会失效
        saved_consumer_id = test_consumer.consumer_id

        # Test missing consumer_id
        message_no_consumer = SentMessage(
            bot_id="test_bot", message_type="text", content={"text": "Test"}
        )
        db_session.add(message_no_consumer)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing bot_id
        message_no_bot = SentMessage(
            consumer_id=saved_consumer_id, message_type="text", content={"text": "Test"}
        )
        db_session.add(message_no_bot)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing message_type
        message_no_type = SentMessage(
            consumer_id=saved_consumer_id, bot_id="test_bot", content={"text": "Test"}
        )
        db_session.add(message_no_type)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing content
        message_no_content = SentMessage(
            consumer_id=saved_consumer_id, bot_id="test_bot", message_type="text"
        )
        db_session.add(message_no_content)

        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_notification_required_fields(self, db_session, test_consumer):
        """Test that required fields for Notification are enforced"""
        # 保存 consumer_id，因为 rollback 后 test_consumer 实例会失效
        saved_consumer_id = test_consumer.consumer_id

        # Test missing consumer_id
        notification_no_consumer = Notification(
            notification_type="test", title="Test", content="Test"
        )
        db_session.add(notification_no_consumer)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing notification_type
        notification_no_type = Notification(
            consumer_id=saved_consumer_id, title="Test", content="Test"
        )
        db_session.add(notification_no_type)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing title
        notification_no_title = Notification(
            consumer_id=saved_consumer_id, notification_type="test", content="Test"
        )
        db_session.add(notification_no_title)

        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

        # Test missing content
        notification_no_content = Notification(
            consumer_id=saved_consumer_id, notification_type="test", title="Test"
        )
        db_session.add(notification_no_content)

        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_audit_log_required_fields(self, db_session, test_consumer):
        """Test that required fields for AuditLog are enforced"""
        # Test missing action
        audit_log_no_action = AuditLog(
            consumer_id=test_consumer.consumer_id,
            resource_type="test",
            resource_id="test",
        )
        db_session.add(audit_log_no_action)

        with pytest.raises(IntegrityError):
            db_session.commit()

        # Action is required, so this should fail
        db_session.rollback()


class TestSecurityFeatures:
    """Test suite for security-related features"""

    def test_hmac_comparison_safety(self, db_session):
        """Test that HMAC comparison is timing-safe (C03: bcrypt for secrets)"""
        consumer = Consumer(name="Security Test", type="test")
        # C03: 保存明文 secret 用于验证
        plain_secret = consumer._plain_api_secret
        db_session.add(consumer)
        db_session.commit()

        # Test API key verification with various inputs
        assert consumer.verify_api_key(consumer.api_key) is True
        assert consumer.verify_api_key("wrong_key") is False
        assert consumer.verify_api_key("") is False
        assert consumer.verify_api_key("a" * 1000) is False  # Long input

        # Test API secret verification (C03: 使用明文验证 bcrypt 哈希)
        assert consumer.verify_api_secret(plain_secret) is True
        assert consumer.verify_api_secret("wrong_secret") is False
        assert consumer.verify_api_secret("") is False
        assert consumer.verify_api_secret("a" * 1000) is False  # Long input

    def test_signature_security(self, db_session):
        """Test signature methods are deprecated after C03 bcrypt migration"""
        consumer = Consumer(name="Signature Test", type="test")
        db_session.add(consumer)
        db_session.commit()

        data = "sensitive_data"
        timestamp = "1234567890"

        # C03: generate_signature / verify_signature 已废弃
        with pytest.raises(NotImplementedError):
            consumer.generate_signature(data, timestamp)

        with pytest.raises(NotImplementedError):
            consumer.verify_signature(data, timestamp, "any_signature")

    def test_api_key_unpredictability(self):
        """Test that generated API keys are unpredictable"""
        consumers = []
        for i in range(10):
            consumer = Consumer(name=f"Test {i}", type="test")
            consumers.append(consumer)

        # All API keys should be unique
        api_keys = [c.api_key for c in consumers]
        assert len(set(api_keys)) == len(api_keys)

        # All API secrets should be unique
        api_secrets = [c.api_secret for c in consumers]
        assert len(set(api_secrets)) == len(api_secrets)

        # All consumer IDs should be unique
        consumer_ids = [c.consumer_id for c in consumers]
        assert len(set(consumer_ids)) == len(consumer_ids)

    def test_consumer_id_format(self):
        """Test that consumer IDs follow the expected format"""
        consumer = Consumer(name="Format Test", type="test")

        # Should start with "cons_"
        assert consumer.consumer_id.startswith("cons_")

        # Should be 21 characters total (cons_ + 16 hex chars)
        assert len(consumer.consumer_id) == 21

        # The hex part should only contain valid hex characters
        hex_part = consumer.consumer_id[5:]  # Remove "cons_" prefix
        assert all(c in "0123456789abcdef" for c in hex_part)

    def test_api_key_format(self):
        """Test that API keys follow the expected format"""
        consumer = Consumer(name="Format Test", type="test")

        # Should start with "fg_"
        assert consumer.api_key.startswith("fg_")

        # Should be 35 characters total (fg_ + 32 alphanumeric chars)
        assert len(consumer.api_key) == 35

        # The key part should only contain alphanumeric characters
        key_part = consumer.api_key[3:]  # Remove "fg_" prefix
        assert key_part.isalnum()


class TestPerformanceAndEdgeCases:
    """Test suite for performance and edge cases"""

    def test_large_json_fields(self, db_session, test_consumer):
        """Test handling of large JSON fields"""
        # Test large metadata
        large_metadata = {"data": "x" * 10000}
        consumer = Consumer(
            name="Large Data Test",
            type="test",
            consumer_metadata=large_metadata,
            permissions=[f"permission_{i}" for i in range(50)],
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.consumer_metadata == large_metadata
        assert len(consumer.permissions) == 50

        # Test large message content
        large_content = {"text": "x" * 50000}
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content=large_content,
        )
        db_session.add(message)
        db_session.commit()
        db_session.refresh(message)

        assert message.content == large_content

    def test_unicode_handling(self, db_session, test_consumer):
        """Test handling of Unicode characters"""
        # Test Unicode in consumer fields
        consumer = Consumer(
            name="测试消费者 🚀",
            type="test",
            description="Description with émojis 🎉 and 中文",
            owner_name="张三",
            owner_email="test@例子.com",
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.name == "测试消费者 🚀"
        assert consumer.description == "Description with émojis 🎉 and 中文"
        assert consumer.owner_name == "张三"
        assert consumer.owner_email == "test@例子.com"

        # Test Unicode in message content
        unicode_content = {
            "text": "Hello 世界! 🌍",
            "card": {"title": "测试卡片", "emoji": "🎉"},
        }
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="card",
            content=unicode_content,
        )
        db_session.add(message)
        db_session.commit()
        db_session.refresh(message)

        assert message.content == unicode_content

    def test_null_handling(self, db_session):
        """Test proper handling of NULL values"""
        # Test consumer with minimal NULL-able fields
        consumer = Consumer(
            name="NULL Test",
            type="test",
            description=None,
            owner_name=None,
            owner_email=None,
            webhook_url=None,
            created_by=None,
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.description is None
        assert consumer.owner_name is None
        assert consumer.owner_email is None
        assert consumer.webhook_url is None
        assert consumer.created_by is None

        # Test message with NULL-able fields (M14: SentMessage 字段名变更)
        message = SentMessage(
            consumer_id=consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test"},
            raw_content=None,
            sender_id=None,
            target_chat_id=None,
            target_thread_id=None,
            error_message=None,
            ip_address=None,
            user_agent=None,
            request_id=None,
        )
        db_session.add(message)
        db_session.commit()
        db_session.refresh(message)

        assert message.raw_content is None
        assert message.sender_id is None
        assert message.target_chat_id is None
        assert message.target_thread_id is None
        assert message.error_message is None
        assert message.ip_address is None
        assert message.user_agent is None
        assert message.request_id is None
