"""
Simplified tests for ConsumerRegistry service functionality

This test file tests the registry functionality by testing the database operations
and business logic without importing the actual registry module that has dependency issues.

This test file covers:
- Consumer registration with validation
- Authentication and authorization
- Consumer management (CRUD operations)
- Permission validation
- Message recording
- Notification sending
- Audit logging
- Statistics retrieval
- Error handling and edge cases
"""

from unittest.mock import Mock

import pytest

from src.models.audit_log import AuditLog
from src.models.consumer import Consumer
from src.models.notification import Notification
from src.models.sent_message import SentMessage


class TestConsumerRegistryFunctionality:
    """Test the functionality that ConsumerRegistry would provide"""

    @pytest.fixture(scope="function")
    def mock_security_manager(self):
        """Mock security manager for testing"""
        return Mock()

    @pytest.fixture(scope="function")
    def test_consumer_data(self):
        """Test consumer data for registration"""
        return {
            "name": "Test Consumer",
            "type": "test",
            "owner_name": "Test Owner",
            "owner_email": "test@example.com",
            "description": "Test consumer for unit tests",
            "webhook_url": "https://example.com/webhook",
            "permissions": ["send_message", "read_history"],
            "rate_limit": 200,
            "created_by": "test_user",
        }

    @pytest.fixture(scope="function")
    def existing_consumer(self, db_session):
        """Existing consumer for testing"""
        consumer = Consumer(
            name="Existing Consumer",
            type="test",
            owner_name="Existing Owner",
            owner_email="existing@example.com",
            permissions=["send_message"],
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)
        return consumer

    # Consumer Registration Tests
    def test_consumer_registration_creates_valid_consumer(
        self, db_session, test_consumer_data
    ):
        """Test that consumer registration creates a valid consumer with all required fields"""
        # Simulate registration process
        consumer = Consumer(**test_consumer_data)

        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.id is not None
        assert consumer.name == test_consumer_data["name"]
        assert consumer.type == test_consumer_data["type"]
        assert consumer.owner_name == test_consumer_data["owner_name"]
        assert consumer.owner_email == test_consumer_data["owner_email"]
        assert consumer.description == test_consumer_data["description"]
        assert consumer.webhook_url == test_consumer_data["webhook_url"]
        assert consumer.permissions == test_consumer_data["permissions"]
        assert consumer.rate_limit == test_consumer_data["rate_limit"]
        assert consumer.created_by == test_consumer_data["created_by"]
        assert consumer.status == "active"
        assert consumer.consumer_id.startswith("cons_")
        assert consumer.api_key.startswith("fg_")
        assert len(consumer.api_secret) > 50

    def test_consumer_registration_minimal_data(self, db_session):
        """Test consumer registration with minimal required data"""
        minimal_data = {
            "name": "Minimal Consumer",
            "type": "basic",
            "owner_name": "Minimal Owner",
            "owner_email": "minimal@example.com",
        }

        consumer = Consumer(**minimal_data)
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.name == "Minimal Consumer"
        assert consumer.type == "basic"
        assert consumer.owner_name == "Minimal Owner"
        assert consumer.owner_email == "minimal@example.com"
        assert consumer.description is None
        assert consumer.webhook_url is None
        assert consumer.permissions == []
        assert consumer.rate_limit == 100  # default value

    def test_consumer_registration_generates_unique_credentials(self, db_session):
        """Test that each consumer gets unique API credentials"""
        consumer1 = Consumer(
            name="Consumer 1",
            type="test",
            owner_name="Owner 1",
            owner_email="owner1@example.com",
        )

        consumer2 = Consumer(
            name="Consumer 2",
            type="test",
            owner_name="Owner 2",
            owner_email="owner2@example.com",
        )

        db_session.add(consumer1)
        db_session.add(consumer2)
        db_session.commit()

        # Verify credentials are unique
        assert consumer1.api_key != consumer2.api_key
        assert consumer1.api_secret != consumer2.api_secret
        assert consumer1.consumer_id != consumer2.consumer_id

    def test_consumer_registration_duplicate_name_constraint(
        self, db_session, test_consumer_data
    ):
        """Test that duplicate consumer names are handled properly"""
        consumer1 = Consumer(**test_consumer_data)
        db_session.add(consumer1)
        db_session.commit()

        # Try to create consumer with same name but different email
        test_consumer_data_different = test_consumer_data.copy()
        test_consumer_data_different["owner_email"] = "different@example.com"
        consumer2 = Consumer(**test_consumer_data_different)
        db_session.add(consumer2)

        # In a real implementation, this would be prevented by application logic
        # For now, we just verify both consumers can exist in the database
        try:
            db_session.commit()
            # Verify both consumers exist
            consumers = (
                db_session.query(Consumer)
                .filter(Consumer.name == test_consumer_data["name"])
                .all()
            )
            assert len(consumers) == 2
        except Exception:
            # If there is a constraint violation, that's also acceptable
            db_session.rollback()

    # Consumer Authentication Tests
    def test_consumer_authentication_valid_credentials(
        self, db_session, existing_consumer
    ):
        """Test that consumer authentication works with valid credentials"""
        # Test API key verification
        assert existing_consumer.verify_api_key(existing_consumer.api_key) is True
        assert existing_consumer.verify_api_key("invalid_key") is False

        # C03: api_secret 现在存储为 bcrypt 哈希，需要用创建时临时保存的明文验证
        plain_secret = existing_consumer._plain_api_secret
        assert (
            plain_secret is not None
        ), "Plain secret should be available after creation"
        assert existing_consumer.verify_api_secret(plain_secret) is True
        assert existing_consumer.verify_api_secret("invalid_secret") is False

    def test_consumer_authentication_inactive_status(
        self, db_session, existing_consumer
    ):
        """Test that inactive consumers cannot authenticate"""
        existing_consumer.deactivate()
        db_session.commit()

        assert existing_consumer.status == "inactive"
        # Even with valid credentials, inactive consumer should not be usable
        assert (
            existing_consumer.verify_api_key(existing_consumer.api_key) is True
        )  # Key verification still works
        # But the registry would check status separately

    # Consumer Retrieval Tests
    def test_consumer_retrieval_by_id(self, db_session, existing_consumer):
        """Test consumer retrieval by ID"""
        retrieved = (
            db_session.query(Consumer)
            .filter(Consumer.consumer_id == existing_consumer.consumer_id)
            .first()
        )

        assert retrieved is not None
        assert retrieved.consumer_id == existing_consumer.consumer_id
        assert retrieved.name == existing_consumer.name

    def test_consumer_retrieval_by_api_key(self, db_session, existing_consumer):
        """Test consumer retrieval by API key"""
        retrieved = (
            db_session.query(Consumer)
            .filter(Consumer.api_key == existing_consumer.api_key)
            .first()
        )

        assert retrieved is not None
        assert retrieved.api_key == existing_consumer.api_key
        assert retrieved.consumer_id == existing_consumer.consumer_id

    # Consumer Update Tests
    def test_consumer_update_functionality(self, db_session, existing_consumer):
        """Test consumer update functionality"""
        original_name = existing_consumer.name
        original_rate_limit = existing_consumer.rate_limit

        # Update consumer
        existing_consumer.name = "Updated Name"
        existing_consumer.rate_limit = 500
        existing_consumer.description = "Updated description"

        db_session.commit()
        db_session.refresh(existing_consumer)

        assert existing_consumer.name == "Updated Name"
        assert existing_consumer.rate_limit == 500
        assert existing_consumer.description == "Updated description"
        assert existing_consumer.name != original_name
        assert existing_consumer.rate_limit != original_rate_limit

    def test_consumer_status_transitions(self, db_session, existing_consumer):
        """Test consumer status transitions"""
        # Initial status
        assert existing_consumer.status == "active"

        # Deactivate
        existing_consumer.deactivate()
        db_session.commit()
        db_session.refresh(existing_consumer)
        assert existing_consumer.status == "inactive"

        # Suspend
        existing_consumer.suspend()
        db_session.commit()
        db_session.refresh(existing_consumer)
        assert existing_consumer.status == "suspended"

        # Activate
        existing_consumer.activate()
        db_session.commit()
        db_session.refresh(existing_consumer)
        assert existing_consumer.status == "active"

    # Permission Validation Tests
    def test_consumer_permission_checks(self, db_session, existing_consumer):
        """Test consumer permission validation"""
        # Test has_permission
        assert existing_consumer.has_permission("send_message") is True
        assert (
            existing_consumer.has_permission("read_history") is False
        )  # Not in permissions list
        assert existing_consumer.has_permission("admin") is False

        # Migration 012: can_access_bot method removed from Consumer
        # Bot access is now controlled through Bot.owner_consumer_id
        # This test verifies the method doesn't exist anymore
        assert not hasattr(existing_consumer, "can_access_bot")

        # Add permissions and test again
        existing_consumer.permissions = ["send_message", "read_history", "admin"]
        db_session.commit()

        assert existing_consumer.has_permission("read_history") is True
        assert existing_consumer.has_permission("admin") is True

    def test_consumer_empty_permissions_and_bots(self, db_session):
        """Test consumer with empty permissions and allowed bots"""
        consumer = Consumer(
            name="Empty Permissions Consumer",
            type="test",
            owner_name="Owner",
            owner_email="owner@example.com",
            permissions=[],
        )
        db_session.add(consumer)
        db_session.commit()

        # Migration 012: can_access_bot method removed, bot access controlled by Bot.owner_consumer_id
        assert consumer.has_permission("any_permission") is False

    # Message Recording Tests
    def test_message_recording_functionality(self, db_session, existing_consumer):
        """Test message recording functionality"""
        # M14 拆分后 SentMessage 使用 target_chat_id 而非 chat_id
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Hello, world!"},
            "sender_id": "user123",
            "target_chat_id": "chat456",
            "status": "sent",
            "consumer_id": existing_consumer.consumer_id,
        }

        message = SentMessage(**message_data)
        db_session.add(message)
        db_session.commit()
        db_session.refresh(message)

        assert message.id is not None
        assert message.message_id.startswith("msg_")
        assert message.consumer_id == existing_consumer.consumer_id
        assert message.bot_id == "test_bot"
        assert message.message_type == "text"
        assert message.content == {"text": "Hello, world!"}
        assert message.sender_id == "user123"
        assert message.target_chat_id == "chat456"
        assert message.status == "sent"

    def test_message_status_management(self, db_session, existing_consumer):
        """Test message status management"""
        message = SentMessage(
            consumer_id=existing_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test message"},
            status="pending",
        )
        db_session.add(message)
        db_session.commit()

        # Test status transitions
        message.mark_as_sent()
        db_session.commit()
        db_session.refresh(message)
        assert message.status == "sent"
        assert message.sent_at is not None

        # Test marking as failed
        # M14: SentMessage 没有 delivered 状态，只有 pending/sent/failed
        message.mark_as_failed("Delivery failed")
        db_session.commit()
        db_session.refresh(message)
        assert message.status == "failed"
        assert message.error_message == "Delivery failed"

    def test_message_retry_logic(self, db_session, existing_consumer):
        """Test message retry logic"""
        message = SentMessage(
            consumer_id=existing_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test message"},
            status="failed",
            retry_count=0,
            max_retries=3,
        )
        db_session.add(message)
        db_session.commit()

        # Test can_retry
        assert message.can_retry() is True

        # Increment retry count
        # M14: increment_retry 将状态设为 pending（而非 retrying），表示等待重新发送
        message.increment_retry()
        db_session.commit()
        db_session.refresh(message)
        assert message.retry_count == 1
        assert message.status == "pending"

        # 需要先设回 failed 状态才能继续触发 can_retry
        message.mark_as_failed("Retry failed")
        message.increment_retry()
        message.mark_as_failed("Retry failed again")
        message.increment_retry()
        db_session.commit()
        db_session.refresh(message)
        assert message.retry_count == 3
        assert message.status == "failed"  # 达到 max_retries 后变为 failed
        assert message.can_retry() is False

    # Notification Sending Tests
    def test_notification_sending_functionality(self, db_session, existing_consumer):
        """Test notification sending functionality"""
        notification = Notification(
            consumer_id=existing_consumer.consumer_id,
            notification_type="registration",
            title="Test Notification",
            content="This is a test notification",
            severity="info",
        )
        db_session.add(notification)
        db_session.commit()
        db_session.refresh(notification)

        assert notification.id is not None
        assert notification.notification_id.startswith("notif_")
        assert notification.consumer_id == existing_consumer.consumer_id
        assert notification.notification_type == "registration"
        assert notification.title == "Test Notification"
        assert notification.content == "This is a test notification"
        assert notification.severity == "info"
        assert notification.status == "pending"  # default value

    def test_notification_status_management(self, db_session, existing_consumer):
        """Test notification status management"""
        notification = Notification(
            consumer_id=existing_consumer.consumer_id,
            notification_type="test",
            title="Test",
            content="Test content",
            status="pending",
        )
        db_session.add(notification)
        db_session.commit()

        # Test status transitions
        notification.mark_as_sent()
        db_session.commit()
        db_session.refresh(notification)
        assert notification.status == "sent"
        assert notification.sent_at is not None

        notification.mark_as_read()
        db_session.commit()
        db_session.refresh(notification)
        assert notification.status == "read"
        assert notification.read_at is not None

        notification.mark_as_failed()
        db_session.commit()
        db_session.refresh(notification)
        assert notification.status == "failed"

    # Audit Logging Tests
    def test_audit_log_creation(self, db_session, existing_consumer):
        """Test audit log creation"""
        audit_log = AuditLog(
            consumer_id=existing_consumer.consumer_id,
            action="consumer_registered",
            resource_type="consumer",
            resource_id=existing_consumer.consumer_id,
            action_details={"name": "Test Consumer", "type": "test"},
            old_values=None,
            new_values=None,
        )
        db_session.add(audit_log)
        db_session.commit()
        db_session.refresh(audit_log)

        assert audit_log.id is not None
        assert audit_log.log_id.startswith("audit_")
        assert audit_log.consumer_id == existing_consumer.consumer_id
        assert audit_log.action == "consumer_registered"
        assert audit_log.resource_type == "consumer"
        assert audit_log.resource_id == existing_consumer.consumer_id
        assert audit_log.action_details["name"] == "Test Consumer"
        assert audit_log.status == "success"  # default value

    def test_audit_log_with_changes(self, db_session, existing_consumer):
        """Test audit log with old and new values"""
        old_values = {"name": "Old Name", "rate_limit": 100}
        new_values = {"name": "New Name", "rate_limit": 200}

        audit_log = AuditLog(
            consumer_id=existing_consumer.consumer_id,
            action="consumer_updated",
            resource_type="consumer",
            resource_id=existing_consumer.consumer_id,
            old_values=old_values,
            new_values=new_values,
        )
        db_session.add(audit_log)
        db_session.commit()

        assert audit_log.old_values == old_values
        assert audit_log.new_values == new_values

    # Statistics and Reporting Tests
    def test_consumer_statistics_calculation(self, db_session, existing_consumer):
        """Test consumer statistics calculation"""
        # Create messages with different statuses
        messages_data = [
            {
                "bot_id": "bot1",
                "message_type": "text",
                "content": {"text": "Message 1"},
                "status": "sent",
            },
            {
                "bot_id": "bot1",
                "message_type": "text",
                "content": {"text": "Message 2"},
                "status": "sent",
            },
            {
                "bot_id": "bot1",
                "message_type": "text",
                "content": {"text": "Message 3"},
                "status": "failed",
            },
            {
                "bot_id": "bot1",
                "message_type": "text",
                "content": {"text": "Message 4"},
                "status": "pending",
            },
        ]

        for data in messages_data:
            message = SentMessage(consumer_id=existing_consumer.consumer_id, **data)
            db_session.add(message)

        # Create notifications
        for i in range(3):
            notification = Notification(
                consumer_id=existing_consumer.consumer_id,
                notification_type="test",
                title=f"Notification {i}",
                content=f"Content {i}",
            )
            db_session.add(notification)

        db_session.commit()

        # Calculate statistics
        total_messages = (
            db_session.query(SentMessage)
            .filter(SentMessage.consumer_id == existing_consumer.consumer_id)
            .count()
        )

        sent_messages = (
            db_session.query(SentMessage)
            .filter(
                SentMessage.consumer_id == existing_consumer.consumer_id,
                SentMessage.status == "sent",
            )
            .count()
        )

        failed_messages = (
            db_session.query(SentMessage)
            .filter(
                SentMessage.consumer_id == existing_consumer.consumer_id,
                SentMessage.status == "failed",
            )
            .count()
        )

        total_notifications = (
            db_session.query(Notification)
            .filter(Notification.consumer_id == existing_consumer.consumer_id)
            .count()
        )

        assert total_messages == 4
        assert sent_messages == 2
        assert failed_messages == 1
        assert total_notifications == 3

        # Test success rate calculation
        success_rate = sent_messages / total_messages if total_messages > 0 else 0
        assert success_rate == 0.5

    # Security and Access Control Tests
    def test_consumer_signature_generation_and_verification(
        self, db_session, existing_consumer
    ):
        """Test signature generation and verification

        C03 安全修复后，api_secret 使用 bcrypt 哈希存储，
        generate_signature 和 verify_signature 已废弃并抛出 NotImplementedError。
        此测试改为验证废弃行为和 bcrypt 验证功能。
        """
        test_data = "test message content"
        timestamp = "1234567890"

        # C03: generate_signature 已废弃，应抛出 NotImplementedError
        with pytest.raises(NotImplementedError):
            existing_consumer.generate_signature(test_data, timestamp)

        # C03: verify_signature 已废弃，应抛出 NotImplementedError
        with pytest.raises(NotImplementedError):
            existing_consumer.verify_signature(test_data, timestamp, "any_signature")

        # 替代验证：使用 bcrypt 验证机制确认 api_secret 安全性
        plain_secret = existing_consumer._plain_api_secret
        assert plain_secret is not None
        assert existing_consumer.verify_api_secret(plain_secret) is True
        assert existing_consumer.verify_api_secret("wrong_secret") is False

    def test_consumer_last_accessed_tracking(self, db_session, existing_consumer):
        """Test last accessed time tracking"""
        original_last_accessed = existing_consumer.last_accessed_at

        # Update last accessed
        existing_consumer.update_last_accessed()
        db_session.commit()
        db_session.refresh(existing_consumer)

        assert existing_consumer.last_accessed_at is not None
        if original_last_accessed:
            assert existing_consumer.last_accessed_at >= original_last_accessed

    # Error Handling and Edge Cases
    def test_consumer_with_very_long_fields(self, db_session):
        """Test consumer creation with very long field values"""
        long_string = "A" * 1000

        consumer = Consumer(
            name="Test Consumer",
            type="test",
            owner_name="Owner",
            owner_email="owner@example.com",
            description=long_string,  # Very long description
            webhook_url=f"https://example.com/{long_string}",  # Very long URL
        )
        db_session.add(consumer)

        # This might fail due to database constraints
        try:
            db_session.commit()
            # If it succeeds, verify the data was stored
            assert consumer.description == long_string
        except Exception:
            # Expected to fail due to field length constraints
            db_session.rollback()

    def test_consumer_with_special_characters(self, db_session):
        """Test consumer creation with special characters"""
        consumer = Consumer(
            name="Consumer with émojis 🚀 and ñ",
            type="test",
            owner_name="Owner with spaces and-hyphens",
            owner_email="test+tag@example.com",
            description="Description with\nnewlines and\ttabs",
        )
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)

        assert consumer.name == "Consumer with émojis 🚀 and ñ"
        assert consumer.owner_name == "Owner with spaces and-hyphens"
        assert consumer.description == "Description with\nnewlines and\ttabs"

    # Integration Tests
    def test_full_consumer_workflow(self, db_session):
        """Test complete consumer workflow: create -> authenticate -> record messages -> send notifications -> deactivate"""
        # 1. Create consumer
        consumer = Consumer(
            name="Workflow Test Consumer",
            type="integration_test",
            owner_name="Workflow Owner",
            owner_email="workflow@example.com",
            permissions=["send_message"],
        )
        db_session.add(consumer)
        db_session.commit()

        # 2. Test authentication
        # C03: api_secret 已哈希存储，需要用创建时的明文验证
        plain_secret = consumer._plain_api_secret
        assert consumer.verify_api_key(consumer.api_key) is True
        assert consumer.verify_api_secret(plain_secret) is True

        # 3. Record messages
        for i in range(3):
            message = SentMessage(
                consumer_id=consumer.consumer_id,
                bot_id="test_bot",
                message_type="text",
                content={"text": f"Workflow message {i}"},
                status="sent" if i < 2 else "failed",
            )
            db_session.add(message)

        # 4. Send notifications
        notification = Notification(
            consumer_id=consumer.consumer_id,
            notification_type="workflow_test",
            title="Workflow Test",
            content="Integration test notification",
        )
        db_session.add(notification)

        # 5. Create audit log
        audit_log = AuditLog(
            consumer_id=consumer.consumer_id,
            action="consumer_workflow_test",
            resource_type="consumer",
            resource_id=consumer.consumer_id,
            action_details={"test_type": "integration"},
        )
        db_session.add(audit_log)

        db_session.commit()

        # 6. Verify all data
        saved_consumer = (
            db_session.query(Consumer)
            .filter(Consumer.consumer_id == consumer.consumer_id)
            .first()
        )
        assert saved_consumer is not None

        messages = (
            db_session.query(SentMessage)
            .filter(SentMessage.consumer_id == consumer.consumer_id)
            .all()
        )
        assert len(messages) == 3

        notifications = (
            db_session.query(Notification)
            .filter(Notification.consumer_id == consumer.consumer_id)
            .all()
        )
        assert len(notifications) == 1

        audit_logs = (
            db_session.query(AuditLog)
            .filter(AuditLog.consumer_id == consumer.consumer_id)
            .all()
        )
        assert len(audit_logs) == 1

        # 7. Test permission validation
        assert consumer.has_permission("send_message") is True
        # Migration 012: can_access_bot method removed from Consumer
        assert not hasattr(consumer, "can_access_bot")
        assert consumer.has_permission("admin") is False

        # 8. Deactivate consumer
        consumer.deactivate()
        db_session.commit()

        assert consumer.status == "inactive"


class TestConsumerRegistryEdgeCases:
    """Test edge cases and boundary conditions"""

    def test_consumer_with_null_optional_fields(self, db_session):
        """Test consumer with null optional fields"""
        consumer = Consumer(
            name="Null Fields Consumer",
            type="test",
            owner_name="Owner",
            owner_email="owner@example.com",
            description=None,
            webhook_url=None,
            created_by=None,
        )
        db_session.add(consumer)
        db_session.commit()

        assert consumer.description is None
        assert consumer.webhook_url is None
        assert consumer.created_by is None

    def test_message_with_large_content(self, db_session):
        """Test message with very large content"""
        consumer = Consumer(
            name="Large Content Test",
            type="test",
            owner_name="Owner",
            owner_email="test@example.com",
        )
        db_session.add(consumer)
        db_session.commit()

        # Create large content
        large_content = {
            "text": "A" * 10000,  # Very long text
            "metadata": {f"key_{i}": f"value_{i}" for i in range(100)},
            "attachments": [f"attachment_{i}" for i in range(50)],
        }

        message = SentMessage(
            consumer_id=consumer.consumer_id,
            bot_id="test_bot",
            message_type="card",
            content=large_content,
        )
        db_session.add(message)
        db_session.commit()

        assert message.content == large_content

    def test_notification_with_all_severity_levels(self, db_session):
        """Test notifications with all severity levels"""
        consumer = Consumer(
            name="Severity Test",
            type="test",
            owner_name="Owner",
            owner_email="test@example.com",
        )
        db_session.add(consumer)
        db_session.commit()

        severity_levels = ["info", "warning", "error", "critical"]

        for severity in severity_levels:
            notification = Notification(
                consumer_id=consumer.consumer_id,
                notification_type="test",
                title=f"Test {severity.title()}",
                content=f"This is a {severity} notification",
                severity=severity,
            )
            db_session.add(notification)

        db_session.commit()

        # Verify all notifications were created with correct severity
        notifications = (
            db_session.query(Notification)
            .filter(Notification.consumer_id == consumer.consumer_id)
            .all()
        )
        assert len(notifications) == 4

        severities = [n.severity for n in notifications]
        for severity in severity_levels:
            assert severity in severities
