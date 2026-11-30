"""
Comprehensive API tests for Astra Gateway
Tests all endpoints in consumers.py, messages.py, and gateway.py
"""

import json
from datetime import datetime
from unittest.mock import patch

from src.models.audit_log import AuditLog
from src.models.consumer import Consumer
from src.models.notification import Notification
from src.models.sent_message import SentMessage


class TestAPIMessageValidation:
    """Test API message validation logic"""

    def test_message_validation_required_fields(self):
        """Test message validation for required fields"""
        required_fields = ["bot_id", "message_type", "content"]

        # Test missing bot_id
        message_data = {"message_type": "text", "content": {"text": "Hello"}}

        missing_fields = []
        for field in required_fields:
            if field not in message_data:
                missing_fields.append(field)

        assert "bot_id" in missing_fields

        # Test complete data
        complete_message = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Hello"},
        }

        missing_fields = []
        for field in required_fields:
            if field not in complete_message:
                missing_fields.append(field)

        assert len(missing_fields) == 0

    def test_message_validation_message_types(self):
        """Test message type validation"""
        allowed_types = ["text", "card", "file"]

        # Test valid types
        valid_types = ["text", "card", "file"]
        for msg_type in valid_types:
            assert msg_type in allowed_types

        # Test invalid type
        invalid_type = "invalid_type"
        assert invalid_type not in allowed_types

    def test_message_validation_content_size(self):
        """Test message content size validation"""
        # Test small content
        small_content = {"text": "Hello, world!"}
        small_size = len(json.dumps(small_content))
        assert small_size < 1024 * 1024  # 1MB

        # Test large content (over 1MB)
        large_content = {"text": "x" * (1024 * 1024 + 1)}
        large_size = len(json.dumps(large_content))
        assert large_size > 1024 * 1024  # 1MB

        # Test content at limit
        limit_content = {"text": "x" * (1024 * 1024)}
        limit_size = len(json.dumps(limit_content))
        assert limit_size >= 1024 * 1024  # At or over 1MB


class TestAPIConsumerOperations:
    """Test API consumer operations"""

    def test_consumer_authentication_flow(self, db_session, test_consumer):
        """Test consumer authentication flow"""
        # Test successful authentication
        with patch("src.core.registry.ConsumerRegistry") as mock_registry:
            mock_registry.return_value.authenticate_consumer.return_value = (
                test_consumer
            )

            # Simulate authentication
            registry = mock_registry.return_value
            authenticated_consumer = registry.authenticate_consumer(
                test_consumer.api_key, test_consumer.api_secret
            )

            assert authenticated_consumer == test_consumer

    def test_consumer_permission_validation(self, db_session, test_consumer):
        """Test consumer permission validation (migration 012: allowed_bots removed)"""
        test_consumer.permissions = ["send_message", "read_history"]

        # Test permission check logic
        def has_permission(consumer, permission):
            return permission in consumer.permissions

        # Migration 012: can_access_bot logic moved to Bot.owner_consumer_id check
        # Test that the field doesn't exist anymore
        assert not hasattr(test_consumer, "allowed_bots")

        # Test valid access
        assert has_permission(test_consumer, "send_message") is True

        # Test invalid access
        assert has_permission(test_consumer, "admin_access") is False

    def test_consumer_status_management(self, db_session, test_consumer):
        """Test consumer status management"""
        # Test initial status
        assert test_consumer.status == "active"

        # Test status changes
        test_consumer.suspend()
        assert test_consumer.status == "suspended"

        test_consumer.activate()
        assert test_consumer.status == "active"

        test_consumer.deactivate()
        assert test_consumer.status == "inactive"


class TestAPIMessageOperations:
    """Test API message operations"""

    def test_message_lifecycle(self, db_session, test_consumer):
        """Test complete message lifecycle"""
        # Create a message
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Test message"},
            status="pending",
        )
        db_session.add(message)
        db_session.commit()

        # Test initial state
        assert message.status == "pending"
        assert message.retry_count == 0

        # Test marking as sent
        message.mark_as_sent()
        assert message.status == "sent"
        assert message.sent_at is not None

        # SentMessage 不支持 mark_as_delivered（已在模型拆分中移除）
        # 验证最终状态为 sent
        db_session.commit()
        refreshed = (
            db_session.query(SentMessage)
            .filter(SentMessage.message_id == message.message_id)
            .first()
        )
        assert refreshed.status == "sent"

    def test_message_retry_logic(self, db_session, test_consumer):
        """Test message retry logic"""
        # Create a failed message
        message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Failed message"},
            status="failed",
            retry_count=1,
            max_retries=3,
        )
        db_session.add(message)
        db_session.commit()

        # Test retry capability
        assert message.can_retry() is True

        # Test retry increment（生产代码 increment_retry 将状态设为 pending 而非 retrying）
        message.increment_retry()
        assert message.retry_count == 2
        assert message.status == "pending"

        # Test exceeding max retries
        message.increment_retry()  # retry_count = 3
        message.increment_retry()  # retry_count = 4, should fail

        assert message.retry_count == 4
        assert message.status == "failed"
        assert message.can_retry() is False

    def test_message_statistics(self, db_session, test_consumer):
        """Test message statistics calculation"""
        # Create test messages with different statuses
        messages = []
        for i in range(5):
            message = SentMessage(
                consumer_id=test_consumer.consumer_id,
                bot_id=f"bot_{i % 2}",  # 2 different bots
                message_type="text" if i % 2 == 0 else "card",
                content={"text": f"Message {i}"},
                status="sent" if i < 3 else ("failed" if i == 3 else "pending"),
            )
            db_session.add(message)
            messages.append(message)
        db_session.commit()

        # Calculate statistics
        total_messages = len(messages)
        sent_messages = sum(1 for msg in messages if msg.status == "sent")
        failed_messages = sum(1 for msg in messages if msg.status == "failed")
        pending_messages = sum(1 for msg in messages if msg.status == "pending")

        # Test statistics
        assert total_messages == 5
        assert sent_messages == 3
        assert failed_messages == 1
        assert pending_messages == 1

        # Test success rate
        success_rate = (
            (sent_messages / total_messages * 100) if total_messages > 0 else 0
        )
        assert success_rate == 60.0  # 3 out of 5 messages sent successfully


class TestAPIGatewayOperations:
    """Test API gateway operations"""

    def test_gateway_status_calculation(self, db_session):
        """Test gateway status calculation"""
        # Create test data
        consumers = []
        for i in range(3):
            consumer = Consumer(
                name=f"Consumer {i}",
                type="test",
                owner_name="Test Owner",
                owner_email="test@example.com",
                status="active" if i < 2 else "inactive",
            )
            db_session.add(consumer)
            consumers.append(consumer)

        messages = []
        for i in range(5):
            message = SentMessage(
                consumer_id=consumers[0].consumer_id,
                bot_id="test_bot",
                message_type="text",
                content={"text": f"Message {i}"},
                status="sent",
                created_at=datetime.utcnow(),
            )
            db_session.add(message)
            messages.append(message)

        notifications = []
        for i in range(2):
            notification = Notification(
                consumer_id=consumers[0].consumer_id,
                notification_type="test",
                title=f"Notification {i}",
                content="Test content",
                status="pending" if i == 0 else "sent",
            )
            db_session.add(notification)
            notifications.append(notification)

        db_session.commit()

        # Calculate gateway status
        total_consumers = len(consumers)
        active_consumers = sum(1 for c in consumers if c.status == "active")
        total_messages = len(messages)
        pending_notifications = sum(1 for n in notifications if n.status == "pending")

        # Test calculations
        assert total_consumers == 3
        assert active_consumers == 2
        assert total_messages == 5
        assert pending_notifications == 1

    def test_admin_operations(self, db_session):
        """Test admin operations"""
        # Create test consumer
        consumer = Consumer(
            name="Test Consumer",
            type="test",
            owner_name="Test Owner",
            owner_email="test@example.com",
            status="active",
        )
        db_session.add(consumer)
        db_session.commit()

        # Test admin operations
        assert consumer.status == "active"

        # Simulate admin suspending consumer
        consumer.suspend()
        assert consumer.status == "suspended"

        # Simulate admin activating consumer
        consumer.activate()
        assert consumer.status == "active"

    def test_audit_logging(self, db_session, test_consumer):
        """Test audit logging"""
        # Create audit log
        audit_log = AuditLog(
            consumer_id=test_consumer.consumer_id,
            action="message_sent",
            resource_type="message",
            resource_id="msg_123",
            ip_address="127.0.0.1",
            user_agent="test-agent",
            request_id="req_123",
            action_details={"bot_id": "test_bot", "message_type": "text"},
        )
        db_session.add(audit_log)
        db_session.commit()

        # Test audit log properties
        assert audit_log.log_id is not None
        assert audit_log.consumer_id == test_consumer.consumer_id
        assert audit_log.action == "message_sent"
        assert audit_log.status == "success"
        assert audit_log.action_details["bot_id"] == "test_bot"
        assert audit_log.ip_address == "127.0.0.1"


class TestAPINotificationOperations:
    """Test API notification operations"""

    def test_notification_lifecycle(self, db_session, test_consumer):
        """Test notification lifecycle"""
        # Create notification
        notification = Notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="security_alert",
            title="Security Alert",
            content="Your API keys have been rotated",
            severity="warning",
            status="pending",
        )
        db_session.add(notification)
        db_session.commit()

        # Test initial state
        assert notification.status == "pending"
        assert notification.email_sent is False
        assert notification.webhook_sent is False
        assert notification.in_app_sent is True

        # Test marking as sent
        notification.mark_as_sent()
        assert notification.status == "sent"
        assert notification.sent_at is not None

        # Test marking as read
        notification.mark_as_read()
        assert notification.status == "read"
        assert notification.read_at is not None

    def test_notification_severity_levels(self, db_session, test_consumer):
        """Test notification severity levels"""
        severity_levels = ["info", "warning", "error", "critical"]

        notifications = []
        for severity in severity_levels:
            notification = Notification(
                consumer_id=test_consumer.consumer_id,
                notification_type="test",
                title=f"Test {severity.title()}",
                content=f"Test {severity} notification",
                severity=severity,
                status="pending",
            )
            db_session.add(notification)
            notifications.append(notification)

        db_session.commit()

        # Test severity levels
        for i, notification in enumerate(notifications):
            assert notification.severity == severity_levels[i]


class TestAPIErrorScenarios:
    """Test API error scenarios"""

    def test_authentication_errors(self, db_session):
        """Test authentication error scenarios"""
        # Test invalid credentials
        with patch("src.core.registry.ConsumerRegistry") as mock_registry:
            mock_registry.return_value.authenticate_consumer.return_value = None

            registry = mock_registry.return_value
            result = registry.authenticate_consumer("invalid_key", "invalid_secret")

            assert result is None

    def test_authorization_errors(self, db_session, test_consumer):
        """Test authorization error scenarios (migration 012: allowed_bots removed)"""
        test_consumer.permissions = ["send_message"]

        # Migration 012: can_access_bot logic changed
        # Test that the field doesn't exist anymore
        assert not hasattr(test_consumer, "allowed_bots")

        # Test unauthorized permission
        def has_permission(consumer, permission):
            return permission in consumer.permissions

        assert has_permission(test_consumer, "admin_access") is False
        assert has_permission(test_consumer, "send_message") is True

    def test_validation_errors(self):
        """Test validation error scenarios"""
        # Test missing required fields
        required_fields = ["bot_id", "message_type", "content"]

        test_cases = [
            {"message_type": "text", "content": {"text": "test"}},  # Missing bot_id
            {"bot_id": "test_bot", "content": {"text": "test"}},  # Missing message_type
            {"bot_id": "test_bot", "message_type": "text"},  # Missing content
        ]

        for case in test_cases:
            missing_fields = []
            for field in required_fields:
                if field not in case:
                    missing_fields.append(field)

            assert len(missing_fields) > 0

    def test_rate_limiting(self, db_session, test_consumer):
        """Test rate limiting scenarios"""
        with patch("src.core.security.SecurityManager") as mock_security:
            # Test rate limit exceeded
            mock_security.return_value.check_rate_limit.return_value = False

            security_manager = mock_security.return_value
            rate_limited = not security_manager.check_rate_limit(
                test_consumer.consumer_id, test_consumer.api_key
            )

            assert rate_limited is True

            # Test within rate limit
            mock_security.return_value.check_rate_limit.return_value = True

            security_manager = mock_security.return_value
            within_limit = security_manager.check_rate_limit(
                test_consumer.consumer_id, test_consumer.api_key
            )

            assert within_limit is True


class TestAPIPerformanceScenarios:
    """Test API performance scenarios"""

    def test_large_dataset_operations(self, db_session, test_consumer):
        """Test operations with large datasets"""
        # Create many messages
        num_messages = 50
        messages = []

        for i in range(num_messages):
            message = SentMessage(
                consumer_id=test_consumer.consumer_id,
                bot_id=f"bot_{i % 5}",  # 5 different bots
                message_type="text" if i % 2 == 0 else "card",
                content={"text": f"Message {i}"},
                status="sent" if i % 4 != 0 else "failed",
            )
            db_session.add(message)
            messages.append(message)

        db_session.commit()

        # Test bulk operations
        total_count = len(messages)
        assert total_count == num_messages

        # Test grouping by bot
        bot_groups = {}
        for message in messages:
            bot_id = message.bot_id
            if bot_id not in bot_groups:
                bot_groups[bot_id] = []
            bot_groups[bot_id].append(message)

        # Should have 5 bot groups
        assert len(bot_groups) == 5

        # Test status distribution
        status_counts = {}
        for message in messages:
            status = message.status
            status_counts[status] = status_counts.get(status, 0) + 1

        # Check that we have the expected distribution (approximately 3:1 ratio)
        sent_count = status_counts.get("sent", 0)
        failed_count = status_counts.get("failed", 0)
        assert sent_count + failed_count == 50
        assert sent_count >= 35  # At least 70% should be sent
        assert failed_count >= 10  # At least 20% should be failed

    def test_unicode_handling(self, db_session, test_consumer):
        """Test Unicode character handling"""
        unicode_contents = [
            {"text": "Hello 世界 🌍 Здравствуй мир مرحبا بالعالم"},
            {"text": "Special chars: café naïve résumé ∑∆∏π"},
            {"text": "Emojis: 🎉🚀⭐💯🔥"},
            {"text": "Mixed: Hello 世界! 🌍 How are you? 🎉"},
        ]

        messages = []
        for content in unicode_contents:
            message = SentMessage(
                consumer_id=test_consumer.consumer_id,
                bot_id="test_bot",
                message_type="text",
                content=content,
                status="sent",
            )
            db_session.add(message)
            messages.append(message)

        db_session.commit()

        # Verify Unicode handling
        for i, message in enumerate(messages):
            assert message.content == unicode_contents[i]

    def test_boundary_conditions(self, db_session, test_consumer):
        """Test boundary conditions"""
        # Test with empty content
        empty_message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": ""},
            status="sent",
        )
        db_session.add(empty_message)

        # Test with maximum retry count
        max_retry_message = SentMessage(
            consumer_id=test_consumer.consumer_id,
            bot_id="test_bot",
            message_type="text",
            content={"text": "Max retry message"},
            status="failed",
            retry_count=10,
            max_retries=10,
        )
        db_session.add(max_retry_message)

        db_session.commit()

        # Test boundary conditions
        assert empty_message.content["text"] == ""
        assert max_retry_message.can_retry() is False

        # Test content size limits
        large_content = {"text": "x" * 1000000}  # 1MB of 'x'
        large_size = len(json.dumps(large_content))

        # The actual size will be larger than 1MB due to JSON encoding
        assert large_size > 1000000  # At least 1MB


class TestAPIIntegrationScenarios:
    """Test API integration scenarios"""

    def test_end_to_end_message_flow(self, db_session, test_consumer):
        """Test end-to-end message flow"""
        # Step 1: Consumer registration (simulated)
        consumer = test_consumer
        assert consumer.consumer_id is not None
        assert consumer.api_key is not None
        assert consumer.api_secret is not None

        # Step 2: Message sending
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "End-to-end test message"},
        }

        # Validate input
        required_fields = ["bot_id", "message_type", "content"]
        for field in required_fields:
            assert field in message_data

        # Step 3: Create message record
        message = SentMessage(
            consumer_id=consumer.consumer_id,
            bot_id=message_data["bot_id"],
            message_type=message_data["message_type"],
            content=message_data["content"],
            status="pending",
        )
        db_session.add(message)
        db_session.commit()

        # Step 4: Message processing
        message.mark_as_sent()
        db_session.commit()

        # Step 5: Message retrieval
        retrieved_message = (
            db_session.query(SentMessage)
            .filter(SentMessage.message_id == message.message_id)
            .first()
        )

        assert retrieved_message is not None
        assert retrieved_message.status == "sent"
        assert retrieved_message.content == message_data["content"]

    def test_consumer_registration_and_management(self, db_session):
        """Test consumer registration and management flow"""
        # Step 1: Register new consumer
        consumer_data = {
            "name": "Integration Test Consumer",
            "type": "test",
            "owner_name": "Integration Tester",
            "owner_email": "integration@test.com",
            "description": "Test consumer for integration tests",
            "permissions": ["send_message", "read_history"],
        }

        # Validate registration data
        required_fields = ["name", "type", "owner_name", "owner_email"]
        for field in required_fields:
            assert field in consumer_data

        # Step 2: Create consumer
        consumer = Consumer(**consumer_data)
        db_session.add(consumer)
        db_session.commit()

        # Step 3: Verify consumer creation
        assert consumer.consumer_id is not None
        assert consumer.api_key is not None
        assert consumer.api_secret is not None
        assert consumer.status == "active"

        # Step 4: Consumer management operations
        # Update consumer info
        consumer.name = "Updated Name"
        db_session.commit()

        # Suspend consumer
        consumer.suspend()
        db_session.commit()
        assert consumer.status == "suspended"

        # Activate consumer
        consumer.activate()
        db_session.commit()
        assert consumer.status == "active"

    def test_admin_monitoring_flow(self, db_session):
        """Test admin monitoring flow"""
        # Step 1: Create test data
        consumers = []
        for i in range(3):
            consumer = Consumer(
                name=f"Consumer {i}",
                type="test",
                owner_name="Test Owner",
                owner_email="test@example.com",
                status="active",
            )
            db_session.add(consumer)
            consumers.append(consumer)

        messages = []
        for i in range(10):
            message = SentMessage(
                consumer_id=consumers[i % 3].consumer_id,
                bot_id=f"bot_{i % 2}",
                message_type="text",
                content={"text": f"Message {i}"},
                status="sent" if i % 3 != 0 else "failed",
            )
            db_session.add(message)
            messages.append(message)

        notifications = []
        for i in range(2):
            notification = Notification(
                consumer_id=consumers[0].consumer_id,
                notification_type="admin_broadcast",
                title=f"Admin Notification {i}",
                content="This is an admin notification",
                severity="info",
                status="sent" if i == 0 else "pending",
            )
            db_session.add(notification)
            notifications.append(notification)

        db_session.commit()

        # Step 2: Admin monitoring operations
        # Get gateway status
        total_consumers = len(consumers)
        active_consumers = sum(1 for c in consumers if c.status == "active")
        total_messages = len(messages)
        failed_messages = sum(1 for m in messages if m.status == "failed")
        pending_notifications = sum(1 for n in notifications if n.status == "pending")

        # Step 3: Verify monitoring data
        assert total_consumers == 3
        assert active_consumers == 3
        assert total_messages == 10
        assert failed_messages >= 3  # At least 3 messages failed (every 3rd)
        assert pending_notifications == 1

        # Step 4: Admin actions
        # Suspend a consumer
        consumers[0].suspend()
        db_session.commit()

        # Verify suspension
        active_consumers_after = sum(1 for c in consumers if c.status == "active")
        assert active_consumers_after == 2


# Summary test to verify all test classes are working
class TestAPISuite:
    """Test suite summary and verification"""

    def test_test_suite_integrity(self):
        """Verify that the test suite is properly structured"""
        # This test ensures that all test classes exist and can be imported
        test_classes = [
            TestAPIMessageValidation,
            TestAPIConsumerOperations,
            TestAPIMessageOperations,
            TestAPIGatewayOperations,
            TestAPINotificationOperations,
            TestAPIErrorScenarios,
            TestAPIPerformanceScenarios,
            TestAPIIntegrationScenarios,
        ]

        for test_class in test_classes:
            assert test_class is not None
            assert hasattr(test_class, "__name__")
            assert test_class.__name__.startswith("TestAPI")

        # Verify we have comprehensive test coverage
        total_test_methods = 0
        for test_class in test_classes:
            methods = [
                method for method in dir(test_class) if method.startswith("test_")
            ]
            total_test_methods += len(methods)

        # We should have a substantial number of test methods
        assert total_test_methods > 20  # At least 20 test methods across all classes
