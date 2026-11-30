"""
Comprehensive tests for ConsumerRegistry service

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

from unittest.mock import Mock, patch

import pytest

# Import registry
from src.core.registry import ConsumerRegistry

# Import security manager first
from src.core.security import SecurityManager
from src.models.audit_log import AuditLog

# Import models
from src.models.consumer import Consumer
from src.models.notification import Notification
from src.models.sent_message import SentMessage


class TestConsumerRegistry:
    """Test suite for ConsumerRegistry service"""

    @pytest.fixture(scope="function")
    def mock_security_manager(self):
        """Mock security manager for testing"""
        return Mock(spec=SecurityManager)

    @pytest.fixture(scope="function")
    def registry(self, db_session, mock_security_manager):
        """Consumer registry instance with mocked dependencies"""
        return ConsumerRegistry(db_session, mock_security_manager)

    @pytest.fixture(scope="function")
    def test_consumer_data(self):
        """Test consumer data for registration"""
        return {
            "name": "Test Consumer",
            "consumer_type": "test",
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
        # C03: api_secret 现在是 bcrypt 哈希，保存明文用于测试验证
        plain_secret = consumer._plain_api_secret
        db_session.add(consumer)
        db_session.commit()
        db_session.refresh(consumer)
        consumer._test_plain_secret = plain_secret
        return consumer

    # Consumer Registration Tests
    def test_register_consumer_success(self, registry, db_session, test_consumer_data):
        """Test successful consumer registration"""
        consumer = registry.register_consumer(**test_consumer_data)

        assert consumer is not None
        assert consumer.name == test_consumer_data["name"]
        assert consumer.type == test_consumer_data["consumer_type"]
        assert consumer.owner_name == test_consumer_data["owner_name"]
        assert consumer.owner_email == test_consumer_data["owner_email"]
        assert consumer.description == test_consumer_data["description"]
        assert consumer.webhook_url == test_consumer_data["webhook_url"]
        assert consumer.permissions == test_consumer_data["permissions"]
        assert consumer.rate_limit == test_consumer_data["rate_limit"]
        assert consumer.created_by == test_consumer_data["created_by"]
        assert consumer.status == "active"

        # Verify consumer exists in database
        saved_consumer = (
            db_session.query(Consumer)
            .filter(Consumer.consumer_id == consumer.consumer_id)
            .first()
        )
        assert saved_consumer is not None

    def test_register_consumer_minimal_data(self, registry, db_session):
        """Test consumer registration with minimal required data"""
        minimal_data = {
            "name": "Minimal Consumer",
            "consumer_type": "basic",
            "owner_name": "Minimal Owner",
            "owner_email": "minimal@example.com",
        }

        consumer = registry.register_consumer(**minimal_data)

        assert consumer is not None
        assert consumer.name == "Minimal Consumer"
        assert consumer.type == "basic"
        assert consumer.owner_name == "Minimal Owner"
        assert consumer.owner_email == "minimal@example.com"
        assert consumer.description is None
        assert consumer.webhook_url is None
        assert consumer.permissions == []
        assert consumer.rate_limit == 100  # default value
        assert consumer.created_by is None

    def test_register_consumer_missing_required_fields(self, registry):
        """Test registration fails with missing required fields"""
        # Missing name
        with pytest.raises(
            ValueError, match="Name, type, and owner email are required"
        ):
            registry.register_consumer(
                name="",
                consumer_type="test",
                owner_name="Owner",
                owner_email="test@example.com",
            )

        # Missing consumer_type
        with pytest.raises(
            ValueError, match="Name, type, and owner email are required"
        ):
            registry.register_consumer(
                name="Test Consumer",
                consumer_type="",
                owner_name="Owner",
                owner_email="test@example.com",
            )

        # Missing owner_email
        with pytest.raises(
            ValueError, match="Name, type, and owner email are required"
        ):
            registry.register_consumer(
                name="Test Consumer",
                consumer_type="test",
                owner_name="Owner",
                owner_email="",
            )

    def test_register_consumer_duplicate_name(
        self, registry, db_session, test_consumer_data
    ):
        """Test registration fails with duplicate consumer name"""
        # Register first consumer
        registry.register_consumer(**test_consumer_data)

        # Try to register with same name
        with pytest.raises(
            ValueError,
            match=f"Consumer with name '{test_consumer_data['name']}' already exists",
        ):
            registry.register_consumer(**test_consumer_data)

    def test_register_consumer_generates_credentials(
        self, registry, test_consumer_data
    ):
        """Test that API credentials are generated automatically"""
        consumer = registry.register_consumer(**test_consumer_data)

        assert consumer.api_key is not None
        assert consumer.api_key.startswith("fg_")
        assert consumer.api_secret is not None
        assert len(consumer.api_secret) > 50
        assert consumer.consumer_id is not None
        assert consumer.consumer_id.startswith("cons_")

    def test_register_consumer_creates_audit_log(
        self, registry, db_session, test_consumer_data
    ):
        """Test that registration creates an audit log entry"""
        consumer = registry.register_consumer(**test_consumer_data)

        audit_logs = (
            db_session.query(AuditLog)
            .filter(
                AuditLog.consumer_id == consumer.consumer_id,
                AuditLog.action == "consumer_registered",
            )
            .all()
        )

        assert len(audit_logs) == 1
        audit_log = audit_logs[0]
        assert audit_log.resource_type == "consumer"
        assert audit_log.resource_id == consumer.consumer_id
        assert audit_log.action_details["name"] == test_consumer_data["name"]
        assert audit_log.action_details["type"] == test_consumer_data["consumer_type"]
        assert (
            audit_log.action_details["owner_email"] == test_consumer_data["owner_email"]
        )

    # Authentication Tests
    def test_authenticate_consumer_success(self, registry, existing_consumer):
        """Test successful consumer authentication"""
        authenticated_consumer = registry.authenticate_consumer(
            existing_consumer.api_key, existing_consumer._test_plain_secret
        )

        assert authenticated_consumer is not None
        assert authenticated_consumer.consumer_id == existing_consumer.consumer_id

    def test_authenticate_consumer_invalid_api_key(self, registry):
        """Test authentication fails with invalid API key"""
        authenticated_consumer = registry.authenticate_consumer(
            "invalid_api_key", "some_secret"
        )

        assert authenticated_consumer is None

    def test_authenticate_consumer_invalid_api_secret(
        self, registry, existing_consumer
    ):
        """Test authentication fails with invalid API secret"""
        authenticated_consumer = registry.authenticate_consumer(
            existing_consumer.api_key, "invalid_secret"
        )

        assert authenticated_consumer is None

    def test_authenticate_consumer_inactive_status(
        self, registry, db_session, existing_consumer
    ):
        """Test authentication fails for inactive consumer"""
        existing_consumer.deactivate()
        db_session.commit()

        authenticated_consumer = registry.authenticate_consumer(
            existing_consumer.api_key, existing_consumer._test_plain_secret
        )

        assert authenticated_consumer is None

    def test_authenticate_consumer_updates_last_accessed(
        self, registry, db_session, existing_consumer
    ):
        """Test that authentication updates last accessed time"""
        original_last_accessed = existing_consumer.last_accessed_at

        registry.authenticate_consumer(
            existing_consumer.api_key, existing_consumer._test_plain_secret
        )

        db_session.refresh(existing_consumer)
        assert existing_consumer.last_accessed_at is not None
        if original_last_accessed:
            assert existing_consumer.last_accessed_at >= original_last_accessed

    # Consumer Retrieval Tests
    def test_get_consumer_success(self, registry, existing_consumer):
        """Test successful consumer retrieval by ID"""
        retrieved_consumer = registry.get_consumer(existing_consumer.consumer_id)

        assert retrieved_consumer is not None
        assert retrieved_consumer.consumer_id == existing_consumer.consumer_id
        assert retrieved_consumer.name == existing_consumer.name

    def test_get_consumer_not_found(self, registry):
        """Test consumer retrieval returns None for non-existent consumer"""
        retrieved_consumer = registry.get_consumer("non_existent_id")
        assert retrieved_consumer is None

    def test_get_consumer_by_api_key_success(self, registry, existing_consumer):
        """Test successful consumer retrieval by API key"""
        retrieved_consumer = registry.get_consumer_by_api_key(existing_consumer.api_key)

        assert retrieved_consumer is not None
        assert retrieved_consumer.consumer_id == existing_consumer.consumer_id
        assert retrieved_consumer.api_key == existing_consumer.api_key

    def test_get_consumer_by_api_key_not_found(self, registry):
        """Test consumer retrieval by API key returns None for invalid key"""
        retrieved_consumer = registry.get_consumer_by_api_key("invalid_api_key")
        assert retrieved_consumer is None

    # Consumer Listing Tests
    def test_list_consumers_all(self, registry, db_session):
        """Test listing all consumers"""
        # Create multiple consumers
        consumers_data = [
            {
                "name": "Consumer 1",
                "consumer_type": "test",
                "owner_name": "Owner 1",
                "owner_email": "owner1@example.com",
            },
            {
                "name": "Consumer 2",
                "consumer_type": "prod",
                "owner_name": "Owner 2",
                "owner_email": "owner2@example.com",
            },
            {
                "name": "Consumer 3",
                "consumer_type": "test",
                "owner_name": "Owner 3",
                "owner_email": "owner3@example.com",
            },
        ]

        for data in consumers_data:
            registry.register_consumer(**data)

        # List all consumers
        all_consumers = registry.list_consumers()
        assert len(all_consumers) >= 3

    def test_list_consumers_by_status(self, registry, db_session):
        """Test listing consumers filtered by status"""
        # Create consumers with different statuses
        active_data = {
            "name": "Active Consumer",
            "consumer_type": "test",
            "owner_name": "Owner",
            "owner_email": "owner@example.com",
        }
        inactive_data = {
            "name": "Inactive Consumer",
            "consumer_type": "test",
            "owner_name": "Owner",
            "owner_email": "owner2@example.com",
        }

        active_consumer = registry.register_consumer(**active_data)
        inactive_consumer = registry.register_consumer(**inactive_data)

        # Deactivate one consumer
        inactive_consumer.deactivate()
        db_session.commit()

        # Filter by active status
        active_consumers = registry.list_consumers(status="active")
        active_ids = [c.consumer_id for c in active_consumers]
        assert active_consumer.consumer_id in active_ids
        assert inactive_consumer.consumer_id not in active_ids

        # Filter by inactive status
        inactive_consumers = registry.list_consumers(status="inactive")
        inactive_ids = [c.consumer_id for c in inactive_consumers]
        assert inactive_consumer.consumer_id in inactive_ids
        assert active_consumer.consumer_id not in inactive_ids

    def test_list_consumers_by_type(self, registry, db_session):
        """Test listing consumers filtered by type"""
        test_data = {
            "name": "Test Consumer",
            "consumer_type": "test",
            "owner_name": "Owner",
            "owner_email": "owner@example.com",
        }
        prod_data = {
            "name": "Prod Consumer",
            "consumer_type": "production",
            "owner_name": "Owner",
            "owner_email": "owner2@example.com",
        }

        test_consumer = registry.register_consumer(**test_data)
        prod_consumer = registry.register_consumer(**prod_data)

        # Filter by test type
        test_consumers = registry.list_consumers(consumer_type="test")
        test_ids = [c.consumer_id for c in test_consumers]
        assert test_consumer.consumer_id in test_ids
        assert prod_consumer.consumer_id not in test_ids

        # Filter by production type
        prod_consumers = registry.list_consumers(consumer_type="production")
        prod_ids = [c.consumer_id for c in prod_consumers]
        assert prod_consumer.consumer_id in prod_ids
        assert test_consumer.consumer_id not in prod_ids

    def test_list_consumers_pagination(self, registry, db_session):
        """Test consumer listing with pagination"""
        # Create multiple consumers
        for i in range(10):
            data = {
                "name": f"Consumer {i}",
                "consumer_type": "test",
                "owner_name": f"Owner {i}",
                "owner_email": f"owner{i}@example.com",
            }
            registry.register_consumer(**data)

        # Test limit
        limited_consumers = registry.list_consumers(limit=3)
        assert len(limited_consumers) == 3

        # Test skip
        skipped_consumers = registry.list_consumers(skip=5, limit=3)
        assert len(skipped_consumers) == 3

        # Test combined skip and limit
        paginated_consumers = registry.list_consumers(skip=2, limit=4)
        assert len(paginated_consumers) == 4

    # Consumer Update Tests
    def test_update_consumer_success(self, registry, db_session, existing_consumer):
        """Test successful consumer update"""
        # H03: update_consumer 使用白名单 ALLOWED_FIELDS，仅允许 name/description/webhook_url/owner_name/owner_email
        updates = {
            "name": "Updated Name",
            "description": "Updated description",
            "webhook_url": "https://updated.com/webhook",
            "owner_name": "Updated Owner",
        }

        updated_consumer = registry.update_consumer(
            existing_consumer.consumer_id, **updates
        )

        assert updated_consumer is not None
        assert updated_consumer.name == "Updated Name"
        assert updated_consumer.description == "Updated description"
        assert updated_consumer.webhook_url == "https://updated.com/webhook"
        assert updated_consumer.owner_name == "Updated Owner"

    def test_update_consumer_not_found(self, registry):
        """Test update returns None for non-existent consumer"""
        updates = {"name": "Updated Name"}
        updated_consumer = registry.update_consumer("non_existent_id", **updates)
        assert updated_consumer is None

    def test_update_consumer_ignores_invalid_fields(
        self, registry, db_session, existing_consumer
    ):
        """Test that update ignores invalid fields"""
        updates = {
            "name": "Updated Name",
            "invalid_field": "should be ignored",
            "another_invalid": 123,
        }

        updated_consumer = registry.update_consumer(
            existing_consumer.consumer_id, **updates
        )

        assert updated_consumer is not None
        assert updated_consumer.name == "Updated Name"
        # Invalid fields should not affect the consumer

    def test_update_consumer_creates_audit_log(
        self, registry, db_session, existing_consumer
    ):
        """Test that consumer update creates audit log with old and new values"""
        original_name = existing_consumer.name
        original_description = existing_consumer.description

        # H03: 仅使用白名单字段 ALLOWED_FIELDS
        updates = {"name": "Updated Name", "description": "Updated description"}

        registry.update_consumer(existing_consumer.consumer_id, **updates)

        audit_logs = (
            db_session.query(AuditLog)
            .filter(
                AuditLog.consumer_id == existing_consumer.consumer_id,
                AuditLog.action == "consumer_updated",
            )
            .all()
        )

        assert len(audit_logs) == 1
        audit_log = audit_logs[0]
        assert audit_log.old_values["name"] == original_name
        assert audit_log.old_values["description"] == original_description
        assert audit_log.new_values["name"] == "Updated Name"
        assert audit_log.new_values["description"] == "Updated description"

    # Consumer Deactivation Tests
    def test_deactivate_consumer_success(self, registry, db_session, existing_consumer):
        """Test successful consumer deactivation"""
        result = registry.deactivate_consumer(existing_consumer.consumer_id)

        assert result is True

        # Verify consumer status
        db_session.refresh(existing_consumer)
        assert existing_consumer.status == "inactive"

    def test_deactivate_consumer_not_found(self, registry):
        """Test deactivation returns False for non-existent consumer"""
        result = registry.deactivate_consumer("non_existent_id")
        assert result is False

    def test_deactivate_consumer_creates_audit_log(
        self, registry, db_session, existing_consumer
    ):
        """Test that deactivation creates an audit log entry"""
        registry.deactivate_consumer(existing_consumer.consumer_id)

        audit_logs = (
            db_session.query(AuditLog)
            .filter(
                AuditLog.consumer_id == existing_consumer.consumer_id,
                AuditLog.action == "consumer_deactivated",
            )
            .all()
        )

        assert len(audit_logs) == 1
        audit_log = audit_logs[0]
        assert audit_log.resource_type == "consumer"
        assert audit_log.resource_id == existing_consumer.consumer_id

    # Consumer Deletion Tests
    def test_delete_consumer_success(self, registry, db_session, existing_consumer):
        """Test successful consumer deletion"""
        result = registry.delete_consumer(existing_consumer.consumer_id)

        assert result is True

        # Verify consumer is deleted
        deleted_consumer = registry.get_consumer(existing_consumer.consumer_id)
        assert deleted_consumer is None

    def test_delete_consumer_not_found(self, registry):
        """Test deletion returns False for non-existent consumer"""
        result = registry.delete_consumer("non_existent_id")
        assert result is False

    def test_delete_consumer_creates_audit_log(
        self, registry, db_session, existing_consumer
    ):
        """Test that deletion creates an audit log entry"""
        consumer_name = existing_consumer.name
        consumer_type = existing_consumer.type

        registry.delete_consumer(existing_consumer.consumer_id)

        audit_logs = (
            db_session.query(AuditLog)
            .filter(AuditLog.action == "consumer_deleted")
            .all()
        )

        assert len(audit_logs) == 1
        audit_log = audit_logs[0]
        assert audit_log.resource_type == "consumer"
        assert audit_log.action_details["name"] == consumer_name
        assert audit_log.action_details["type"] == consumer_type

    # Permission Validation Tests
    def test_validate_consumer_access_success(
        self, registry, existing_consumer, db_session
    ):
        """Test successful access validation (migration 012: requires Bot ownership)"""
        # Migration 012: Need to create Bot with owner_consumer_id for access validation
        from src.models.bot import Bot

        # Create a bot owned by the existing_consumer
        bot = Bot(
            bot_id="test_bot",
            owner_consumer_id=existing_consumer.consumer_id,
            name="Test Bot",
            app_id="test_app_id",
            channel_code=1,  # Feishu channel
            channel_name="feishu",
        )
        db_session.add(bot)
        db_session.commit()

        # Consumer should now have access because they own the bot
        result = registry.validate_consumer_access(
            existing_consumer, "test_bot", "send_message"
        )
        assert result is True

    def test_validate_consumer_access_inactive_consumer(
        self, registry, db_session, existing_consumer
    ):
        """Test access validation fails for inactive consumer"""
        existing_consumer.deactivate()
        db_session.commit()

        result = registry.validate_consumer_access(
            existing_consumer, "test_bot", "send_message"
        )
        assert result is False

    def test_validate_consumer_access_unauthorized_bot(
        self, registry, existing_consumer
    ):
        """Test access validation fails for unauthorized bot"""
        result = registry.validate_consumer_access(
            existing_consumer, "unauthorized_bot", "send_message"
        )
        assert result is False

    def test_validate_consumer_access_missing_permission(
        self, registry, existing_consumer
    ):
        """Test access validation fails for missing permission"""
        result = registry.validate_consumer_access(
            existing_consumer, "test_bot", "admin"
        )
        assert result is False

    def test_validate_consumer_access_no_allowed_bots_field(self, registry, db_session):
        """Test access validation without allowed_bots field (migration 012: removed)"""
        consumer = Consumer(
            name="No Allowed Bots Consumer",
            type="test",
            owner_name="Owner",
            owner_email="owner@example.com",
            permissions=["send_message"],
        )
        db_session.add(consumer)
        db_session.commit()

        # Migration 012: validate_consumer_access now checks Bot.owner_consumer_id
        # Without bot ownership, access should be False
        result = registry.validate_consumer_access(consumer, "any_bot", "send_message")
        assert result is False

    # Message Recording Tests
    def test_record_message_success(self, registry, db_session, existing_consumer):
        """Test successful message recording"""
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Hello, world!"},
            "sender_id": "user123",
            "target_chat_id": "chat456",
            "status": "sent",
        }

        message = registry.record_message(existing_consumer.consumer_id, message_data)

        assert message is not None
        assert message.consumer_id == existing_consumer.consumer_id
        assert message.bot_id == "test_bot"
        assert message.message_type == "text"
        assert message.content == {"text": "Hello, world!"}
        assert message.sender_id == "user123"
        assert message.target_chat_id == "chat456"
        assert message.status == "sent"

        # Verify message exists in database
        saved_message = (
            db_session.query(SentMessage)
            .filter(SentMessage.message_id == message.message_id)
            .first()
        )
        assert saved_message is not None

    def test_record_message_minimal_data(self, registry, db_session, existing_consumer):
        """Test message recording with minimal data"""
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Minimal message"},
        }

        message = registry.record_message(existing_consumer.consumer_id, message_data)

        assert message is not None
        assert message.consumer_id == existing_consumer.consumer_id
        assert message.bot_id == "test_bot"
        assert message.message_type == "text"
        assert message.content == {"text": "Minimal message"}
        assert message.status == "pending"  # default value

    def test_record_message_generates_message_id(self, registry, existing_consumer):
        """Test that message ID is generated automatically"""
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Test message"},
        }

        message = registry.record_message(existing_consumer.consumer_id, message_data)

        assert message.message_id is not None
        assert message.message_id.startswith("msg_")

    # Notification Sending Tests
    def test_send_notification_success(self, registry, db_session, existing_consumer):
        """Test successful notification sending"""
        notification = registry.send_notification(
            consumer_id=existing_consumer.consumer_id,
            notification_type="registration",
            title="Test Notification",
            content="This is a test notification",
            severity="info",
        )

        assert notification is not None
        assert notification.consumer_id == existing_consumer.consumer_id
        assert notification.notification_type == "registration"
        assert notification.title == "Test Notification"
        assert notification.content == "This is a test notification"
        assert notification.severity == "info"
        assert notification.status == "pending"  # default value

        # Verify notification exists in database
        saved_notification = (
            db_session.query(Notification)
            .filter(Notification.notification_id == notification.notification_id)
            .first()
        )
        assert saved_notification is not None

    def test_send_notification_default_severity(
        self, registry, db_session, existing_consumer
    ):
        """Test notification sending with default severity"""
        notification = registry.send_notification(
            consumer_id=existing_consumer.consumer_id,
            notification_type="test",
            title="Test",
            content="Test content",
            # severity not specified, should default to 'info'
        )

        assert notification.severity == "info"

    def test_send_notification_generates_notification_id(
        self, registry, existing_consumer
    ):
        """Test that notification ID is generated automatically"""
        notification = registry.send_notification(
            consumer_id=existing_consumer.consumer_id,
            notification_type="test",
            title="Test",
            content="Test content",
        )

        assert notification.notification_id is not None
        assert notification.notification_id.startswith("notif_")

    # Statistics Tests
    def test_get_consumer_stats_empty(self, registry, db_session, existing_consumer):
        """Test getting stats for consumer with no messages or notifications"""
        stats = registry.get_consumer_stats(existing_consumer.consumer_id)

        assert stats["total_messages"] == 0
        assert stats["sent_messages"] == 0
        assert stats["failed_messages"] == 0
        assert stats["total_notifications"] == 0
        assert stats["success_rate"] == 0

    def test_get_consumer_stats_with_data(
        self, registry, db_session, existing_consumer
    ):
        """Test getting stats for consumer with messages and notifications"""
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
            registry.record_message(existing_consumer.consumer_id, data)

        # Create notifications
        for i in range(3):
            registry.send_notification(
                consumer_id=existing_consumer.consumer_id,
                notification_type="test",
                title=f"Notification {i}",
                content=f"Content {i}",
            )

        stats = registry.get_consumer_stats(existing_consumer.consumer_id)

        assert stats["total_messages"] == 4
        assert stats["sent_messages"] == 2
        assert stats["failed_messages"] == 1
        assert stats["total_notifications"] == 3
        assert stats["success_rate"] == 0.5  # 2 sent out of 4 total

    def test_get_consumer_stats_last_accessed(
        self, registry, db_session, existing_consumer
    ):
        """Test that last accessed time is included in stats"""
        # Update last accessed time
        existing_consumer.update_last_accessed()
        db_session.commit()

        stats = registry.get_consumer_stats(existing_consumer.consumer_id)
        assert stats["last_accessed_at"] is not None

    # Error Handling Tests
    def test_register_consumer_database_error(
        self, registry, db_session, test_consumer_data
    ):
        """Test handling of database errors during registration"""
        # Mock database session to raise exception
        with patch.object(
            db_session, "commit", side_effect=Exception("Database error")
        ):
            with pytest.raises(Exception, match="Database error"):
                registry.register_consumer(**test_consumer_data)

        # Verify consumer was not created
        consumers = (
            db_session.query(Consumer)
            .filter(Consumer.name == test_consumer_data["name"])
            .all()
        )
        assert len(consumers) == 0

    def test_update_consumer_database_error(
        self, registry, db_session, existing_consumer
    ):
        """Test handling of database errors during update"""
        # Mock database session to raise exception
        with patch.object(
            db_session, "commit", side_effect=Exception("Database error")
        ):
            with pytest.raises(Exception, match="Database error"):
                registry.update_consumer(
                    existing_consumer.consumer_id, name="Updated Name"
                )

    def test_record_message_database_error(
        self, registry, db_session, existing_consumer
    ):
        """Test handling of database errors during message recording"""
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Test message"},
        }

        # Mock database session to raise exception
        with patch.object(
            db_session, "commit", side_effect=Exception("Database error")
        ):
            with pytest.raises(Exception, match="Database error"):
                registry.record_message(existing_consumer.consumer_id, message_data)

    def test_send_notification_database_error(
        self, registry, db_session, existing_consumer
    ):
        """Test handling of database errors during notification sending"""
        # Mock database session to raise exception
        with patch.object(
            db_session, "commit", side_effect=Exception("Database error")
        ):
            with pytest.raises(Exception, match="Database error"):
                registry.send_notification(
                    consumer_id=existing_consumer.consumer_id,
                    notification_type="test",
                    title="Test",
                    content="Test content",
                )

    # Integration Tests
    def test_full_consumer_lifecycle(self, registry, db_session):
        """Test complete consumer lifecycle: register -> update -> authenticate -> get_stats -> deactivate -> delete"""
        # 1. Register consumer
        consumer_data = {
            "name": "Lifecycle Test Consumer",
            "consumer_type": "integration_test",
            "owner_name": "Lifecycle Owner",
            "owner_email": "lifecycle@example.com",
            "permissions": ["send_message"],
        }

        consumer = registry.register_consumer(**consumer_data)
        assert consumer is not None

        # 2. Authenticate consumer（C03: api_secret 是 bcrypt 哈希，需使用 _plain_api_secret）
        authenticated = registry.authenticate_consumer(
            consumer.api_key, consumer._plain_api_secret
        )
        assert authenticated is not None
        assert authenticated.consumer_id == consumer.consumer_id

        # 3. Update consumer
        updated = registry.update_consumer(
            consumer.consumer_id, name="Updated Lifecycle Consumer"
        )
        assert updated is not None
        assert updated.name == "Updated Lifecycle Consumer"

        # 4. Record some messages
        for i in range(3):
            registry.record_message(
                consumer.consumer_id,
                {
                    "bot_id": "test_bot",
                    "message_type": "text",
                    "content": {"text": f"Message {i}"},
                    "status": "sent" if i < 2 else "failed",
                },
            )

        # 5. Send notifications
        registry.send_notification(
            consumer_id=consumer.consumer_id,
            notification_type="test",
            title="Lifecycle Test",
            content="Integration test notification",
        )

        # 6. Get statistics
        stats = registry.get_consumer_stats(consumer.consumer_id)
        assert stats["total_messages"] == 3
        assert stats["sent_messages"] == 2
        assert stats["failed_messages"] == 1
        # 注意：register_consumer 内部调用 _send_registration_notification 会自动创建 1 条通知
        # 加上步骤 5 手动发送的 1 条，总共 2 条
        assert stats["total_notifications"] == 2
        assert stats["success_rate"] == 2 / 3

        # 7. Validate access (migration 012: requires Bot ownership)
        from src.models.bot import Bot

        # Create a bot owned by the consumer
        bot = Bot(
            bot_id="test_bot",
            owner_consumer_id=consumer.consumer_id,
            name="Test Bot",
            app_id="test_app_id",
            channel_code=1,  # Feishu channel
            channel_name="feishu",
        )
        db_session.add(bot)
        db_session.commit()

        has_access = registry.validate_consumer_access(
            consumer, "test_bot", "send_message"
        )
        assert has_access is True

        # 8. Deactivate consumer
        deactivated = registry.deactivate_consumer(consumer.consumer_id)
        assert deactivated is True

        # Verify authentication fails after deactivation（C03: 使用 _plain_api_secret）
        auth_after_deactivate = registry.authenticate_consumer(
            consumer.api_key, consumer._plain_api_secret
        )
        assert auth_after_deactivate is None

        # 9. Delete consumer
        # 生产代码 delete_consumer 不处理级联删除，
        # 需要先清理有 NOT NULL FK 约束的关联记录（notifications, sent_messages）
        db_session.query(SentMessage).filter(
            SentMessage.consumer_id == consumer.consumer_id
        ).delete()
        db_session.query(Notification).filter(
            Notification.consumer_id == consumer.consumer_id
        ).delete()
        db_session.commit()

        deleted = registry.delete_consumer(consumer.consumer_id)
        assert deleted is True

        # Verify consumer is gone
        final_consumer = registry.get_consumer(consumer.consumer_id)
        assert final_consumer is None


class TestConsumerRegistryEdgeCases:
    """Test edge cases and boundary conditions"""

    @pytest.fixture(scope="function")
    def registry(self, db_session):
        mock_security = Mock(spec=SecurityManager)
        return ConsumerRegistry(db_session, mock_security)

    def test_register_consumer_with_very_long_name(self, registry):
        """Test registration with very long name

        PostgreSQL 强制 VARCHAR(128) 长度限制，超长名称会被数据库拒绝。
        """
        from sqlalchemy.exc import DataError, OperationalError

        long_name = "A" * 200  # 超过 Consumer.name 的 VARCHAR(128)

        # PostgreSQL 强制字符串长度约束，注册应当失败
        with pytest.raises((DataError, OperationalError)):
            registry.register_consumer(
                name=long_name,
                consumer_type="test",
                owner_name="Owner",
                owner_email="test@example.com",
            )

    def test_register_consumer_with_special_characters(self, registry, db_session):
        """Test registration with special characters in fields"""
        consumer = registry.register_consumer(
            name="Consumer with émojis 🚀 and ñ",
            consumer_type="test",
            owner_name="Owner with spaces and-hyphens",
            owner_email="test+tag@example.com",
            description="Description with\nnewlines and\ttabs",
        )

        assert consumer.name == "Consumer with émojis 🚀 and ñ"
        assert consumer.owner_name == "Owner with spaces and-hyphens"
        assert consumer.description == "Description with\nnewlines and\ttabs"

    def test_update_consumer_all_fields(self, registry, db_session):
        """Test updating all allowed fields at once

        H03 安全修复：update_consumer 使用白名单 ALLOWED_FIELDS，
        仅允许 name/description/webhook_url/owner_name/owner_email。
        其他字段（allowed_bots, permissions, rate_limit, status）会被静默拒绝。
        """
        # Create initial consumer
        consumer = registry.register_consumer(
            name="Original Name",
            consumer_type="test",
            owner_name="Original Owner",
            owner_email="original@example.com",
            description="Original description",
            webhook_url="https://original.com/webhook",
            permissions=["read"],
            rate_limit=100,
        )

        # H03: 仅白名单字段会被更新
        allowed_updates = {
            "name": "Updated Name",
            "description": "Updated description",
            "webhook_url": "https://updated.com/webhook",
            "owner_name": "Updated Owner",
            "owner_email": "updated@example.com",
        }

        # 这些字段不在白名单中，会被静默拒绝
        rejected_updates = {
            "permissions": ["read", "write", "admin"],
            "rate_limit": 1000,
            "status": "active",
        }

        all_updates = {**allowed_updates, **rejected_updates}
        updated = registry.update_consumer(consumer.consumer_id, **all_updates)

        # 验证白名单字段已更新
        for field, expected_value in allowed_updates.items():
            assert (
                getattr(updated, field) == expected_value
            ), f"Allowed field {field} was not updated correctly"

        # 验证非白名单字段保持原值，未被更新
        # Migration 012: allowed_bots field removed from Consumer model
        assert updated.permissions == ["read"]
        assert updated.rate_limit == 100
        assert updated.status == "active"  # 初始默认就是 active，未被修改

    def test_record_message_with_large_content(self, registry, db_session):
        """Test recording message with large content"""
        consumer = registry.register_consumer(
            name="Large Content Test",
            consumer_type="test",
            owner_name="Owner",
            owner_email="test@example.com",
        )

        # Create large content
        large_content = {
            "text": "A" * 10000,  # Very long text
            "metadata": {f"key_{i}": f"value_{i}" for i in range(100)},
            "attachments": [f"attachment_{i}" for i in range(50)],
        }

        message = registry.record_message(
            consumer.consumer_id,
            {"bot_id": "test_bot", "message_type": "card", "content": large_content},
        )

        assert message.content == large_content

    def test_send_notification_all_severity_levels(self, registry, db_session):
        """Test sending notifications with all severity levels"""
        consumer = registry.register_consumer(
            name="Severity Test",
            consumer_type="test",
            owner_name="Owner",
            owner_email="test@example.com",
        )

        severity_levels = ["info", "warning", "error", "critical"]

        for severity in severity_levels:
            notification = registry.send_notification(
                consumer_id=consumer.consumer_id,
                notification_type="test",
                title=f"Test {severity.title()}",
                content=f"This is a {severity} notification",
                severity=severity,
            )

            assert notification.severity == severity

    def test_concurrent_operations_same_consumer(self, registry, db_session):
        """Test concurrent operations on the same consumer"""
        consumer = registry.register_consumer(
            name="Concurrent Test",
            consumer_type="test",
            owner_name="Owner",
            owner_email="test@example.com",
        )

        # Simulate multiple operations
        operations = []

        # Multiple updates
        for i in range(5):
            updated = registry.update_consumer(consumer.consumer_id, name=f"Name {i}")
            operations.append(updated)

        # Multiple message recordings
        for i in range(10):
            message = registry.record_message(
                consumer.consumer_id,
                {
                    "bot_id": "test_bot",
                    "message_type": "text",
                    "content": {"text": f"Message {i}"},
                },
            )
            operations.append(message)

        # Multiple notifications
        for i in range(3):
            notification = registry.send_notification(
                consumer_id=consumer.consumer_id,
                notification_type="test",
                title=f"Notification {i}",
                content=f"Content {i}",
            )
            operations.append(notification)

        # Verify all operations succeeded
        assert len(operations) == 18  # 5 updates + 10 messages + 3 notifications
        assert all(op is not None for op in operations)

        # Verify final state
        # 注意：register_consumer 内部调用 _send_registration_notification 自动创建 1 条通知
        # 加上手动发送的 3 条，总共 4 条
        stats = registry.get_consumer_stats(consumer.consumer_id)
        assert stats["total_messages"] == 10
        assert stats["total_notifications"] == 4
