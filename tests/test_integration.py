"""
Integration Tests for Astra Gateway
Tests end-to-end workflows and component interactions
"""

from datetime import datetime
from unittest.mock import patch

from src.core.registry import ConsumerRegistry
from src.core.security import SecurityManager
from src.mcp.service_discovery import MCPServiceDiscovery
from src.models.audit_log import AuditLog
from src.models.bot import Bot
from src.models.notification import Notification
from src.models.sent_message import SentMessage


class TestEndToEndMessageFlow:
    """测试完整的消息发送流程"""

    def test_complete_message_sending_workflow(self, db_session, test_consumer):
        """测试从消费端注册到消息发送的完整流程"""
        # 初始化服务
        security_manager = SecurityManager(db_session)
        registry = ConsumerRegistry(db_session, security_manager)

        # 1. 验证消费端（使用 bcrypt 哈希前的明文 secret）
        consumer = registry.authenticate_consumer(
            test_consumer.api_key, test_consumer._plain_api_secret
        )
        assert consumer is not None
        assert consumer.consumer_id == test_consumer.consumer_id

        # 迁移012 后权限模型：Bot.owner_consumer_id 匹配即授权，先建 Bot
        db_session.add(
            Bot(
                bot_id="test_bot",
                owner_consumer_id=test_consumer.consumer_id,
                name="Test Bot",
                app_id="test_app_id",
                channel_code=1,
                channel_name="feishu",
            )
        )
        db_session.flush()

        # 2. 验证权限
        can_send = registry.validate_consumer_access(
            consumer, "test_bot", "send_message"
        )
        assert can_send is True

        # 3. 记录消息（SentMessage 使用 target_chat_id）
        message_data = {
            "bot_id": "test_bot",
            "message_type": "text",
            "content": {"text": "Integration test message"},
            "target_chat_id": "test_chat",
        }

        message = registry.record_message(
            consumer_id=consumer.consumer_id, message_data=message_data
        )

        assert message is not None
        assert message.message_id is not None
        assert message.status == "pending"

        # 4. 模拟发送成功
        message.mark_as_sent()
        db_session.commit()

        # 5. 验证消息状态
        updated_message = (
            db_session.query(SentMessage)
            .filter(SentMessage.message_id == message.message_id)
            .first()
        )

        assert updated_message.status == "sent"
        assert updated_message.sent_at is not None

        # 6. 手动记录审计日志并验证审计系统（record_message 不自动写审计日志）
        registry._log_audit_event(
            consumer_id=consumer.consumer_id,
            action="message_sent",
            resource_type="message",
            resource_id=message.message_id,
        )

        audit_logs = (
            db_session.query(AuditLog)
            .filter(
                AuditLog.consumer_id == consumer.consumer_id,
                AuditLog.action == "message_sent",
            )
            .all()
        )

        assert len(audit_logs) > 0

    def test_message_retry_workflow(self, db_session, test_consumer):
        """测试消息重试流程"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 创建失败的消息
        message = registry.record_message(
            consumer_id=test_consumer.consumer_id,
            message_data={
                "bot_id": "test_bot",
                "message_type": "text",
                "content": {"text": "Test retry message"},
            },
        )

        # 2. 标记为失败
        message.mark_as_failed("Network error")
        db_session.commit()

        # 3. 验证可以重试
        assert message.can_retry() is True
        assert message.retry_count == 0

        # 4. 执行重试
        message.increment_retry()

        # 模拟重试成功
        message.mark_as_sent()
        db_session.commit()

        # 5. 验证重试结果
        assert message.status == "sent"
        assert message.retry_count == 1

    def test_message_validation_workflow(self, db_session, test_consumer):
        """测试消息验证流程"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))
        security_manager = SecurityManager(db_session)

        # 1. 测试有效消息
        valid_message = registry.record_message(
            consumer_id=test_consumer.consumer_id,
            message_data={
                "bot_id": "test_bot",
                "message_type": "text",
                "content": {"text": "Valid message"},
            },
        )
        assert valid_message is not None

        # 2. 测试内容清理
        malicious_content = {"text": "<script>alert('xss')</script> Clean text"}

        cleaned_content = security_manager.sanitize_input(
            str(malicious_content["text"])
        )

        # 验证清理效果
        assert "<script>" not in cleaned_content
        assert "Clean text" in cleaned_content


class TestSecurityIntegration:
    """测试安全功能集成"""

    def test_authentication_integration(self, db_session, test_consumer):
        """测试认证流程集成"""
        security_manager = SecurityManager(db_session)
        registry = ConsumerRegistry(db_session, security_manager)

        # 1. 验证有效凭据（使用 bcrypt 哈希前的明文 secret）
        consumer = registry.authenticate_consumer(
            test_consumer.api_key, test_consumer._plain_api_secret
        )
        assert consumer is not None

        # 2. 验证无效凭据
        invalid_consumer = registry.authenticate_consumer(
            "invalid_key", "invalid_secret"
        )
        assert invalid_consumer is None

        # 3. 测试更新消费端名称（白名单允许的字段）
        old_name = test_consumer.name

        updated_consumer = registry.update_consumer(
            test_consumer.consumer_id, name="Updated Consumer Name"
        )

        assert updated_consumer is not None
        assert updated_consumer.name != old_name
        assert updated_consumer.name == "Updated Consumer Name"

        # 4. 验证原凭据仍然有效
        authenticated = registry.authenticate_consumer(
            test_consumer.api_key, test_consumer._plain_api_secret
        )
        assert authenticated is not None

    def test_rate_limiting_integration(self, db_session, test_consumer):
        """测试速率限制集成"""
        security_manager = SecurityManager(db_session)

        # 内存降级模式下默认速率限制是 100 次/分钟
        # 测试在限制范围内的请求都应该被允许
        for i in range(10):
            allowed = security_manager.check_rate_limit(
                test_consumer.consumer_id, test_consumer.api_key
            )
            assert allowed is True

        # 测试超过限制后应被拒绝（模拟达到上限）
        security_manager._rate_limiter._memory_counters[test_consumer.api_key] = [
            datetime.utcnow().timestamp() for _ in range(100)
        ]
        allowed = security_manager.check_rate_limit(
            test_consumer.consumer_id, test_consumer.api_key
        )
        assert allowed is False

    def test_permission_validation_integration(self, db_session, test_consumer):
        """测试权限验证集成"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 迁移012 后权限模型：Bot.owner_consumer_id 匹配即授权，先建 Bot
        db_session.add(
            Bot(
                bot_id="test_bot",
                owner_consumer_id=test_consumer.consumer_id,
                name="Test Bot",
                app_id="test_app_id",
                channel_code=1,
                channel_name="feishu",
            )
        )
        db_session.flush()

        # 1. 测试允许的bot访问
        can_access_allowed = registry.validate_consumer_access(
            test_consumer, "test_bot", "send_message"
        )
        assert can_access_allowed is True

        # 2. 测试不允许的bot访问
        can_access_denied = registry.validate_consumer_access(
            test_consumer, "unauthorized_bot", "send_message"
        )
        assert can_access_denied is False

        # 3. 测试权限检查
        has_permission = registry.validate_consumer_access(
            test_consumer, "test_bot", "read_history"
        )
        assert has_permission is True


class TestMCPIntegration:
    """测试MCP功能集成"""

    def test_service_discovery_integration(self, db_session, test_consumer):
        """测试服务发现集成"""
        # 为 test_consumer 添加 register_service 权限
        test_consumer.permissions = list(test_consumer.permissions) + [
            "register_service"
        ]
        db_session.commit()

        # 初始化服务发现
        service_discovery = MCPServiceDiscovery(db_session)

        # 1. 注册服务
        service_info = {
            "service_id": "integration_test_service",
            "name": "Integration Test Service",
            "description": "Test service for integration",
            "version": "1.0",
            "endpoint": "http://localhost:8000/test",
            "capabilities": ["test_capability", "integration"],
            "metadata": {"environment": "test"},
        }

        service = service_discovery.register_service(
            service_info, test_consumer.consumer_id
        )
        assert service is not None
        assert service.service_id == "integration_test_service"
        assert service.status == "active"

        # 2. 发现服务
        discovered_services = service_discovery.discover_services(
            capability="test_capability"
        )
        assert len(discovered_services) > 0

        # 3. 测试心跳
        heartbeat_result = service_discovery.heartbeat(
            "integration_test_service", test_consumer.consumer_id
        )
        assert heartbeat_result is True

        # 4. 获取服务统计
        stats = service_discovery.get_service_statistics()
        assert stats["total_services"] > 0
        assert "active_services" in stats


class TestDatabaseIntegration:
    """测试数据库操作集成"""

    def test_concurrent_message_operations(self, db_session, test_consumer):
        """测试并发消息操作"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 创建多个消息
        message_ids = []
        for i in range(5):
            message = registry.record_message(
                consumer_id=test_consumer.consumer_id,
                message_data={
                    "bot_id": f"test_bot_{i}",
                    "message_type": "text",
                    "content": {"text": f"Concurrent message {i}"},
                },
            )
            message_ids.append(message.message_id)

        db_session.commit()

        # 2. 验证所有消息都已创建
        for msg_id in message_ids:
            message = (
                db_session.query(SentMessage)
                .filter(SentMessage.message_id == msg_id)
                .first()
            )
            assert message is not None
            assert message.status == "pending"

        # 3. 批量更新状态
        for msg_id in message_ids:
            message = (
                db_session.query(SentMessage)
                .filter(SentMessage.message_id == msg_id)
                .first()
            )
            message.mark_as_sent()

        db_session.commit()

        # 4. 验证批量更新结果
        sent_messages = (
            db_session.query(SentMessage)
            .filter(
                SentMessage.status == "sent",
                SentMessage.consumer_id == test_consumer.consumer_id,
            )
            .count()
        )

        assert sent_messages == 5

    def test_audit_log_integration(self, db_session, test_consumer):
        """测试审计日志集成"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 执行各种操作生成审计日志
        registry._log_audit_event(
            consumer_id=test_consumer.consumer_id,
            action="test_action",
            resource_type="test_resource",
            resource_id="test_id",
            details={"test": "data"},
        )

        registry._log_audit_event(
            consumer_id=test_consumer.consumer_id,
            action="message_sent",
            resource_type="message",
            resource_id="test_msg_id",
            ip_address="127.0.0.1",
        )

        db_session.commit()

        # 2. 验证审计日志
        audit_logs = (
            db_session.query(AuditLog)
            .filter(AuditLog.consumer_id == test_consumer.consumer_id)
            .all()
        )

        assert len(audit_logs) >= 2

        # 3. 验证日志内容
        test_log = next(
            (log for log in audit_logs if log.action == "test_action"), None
        )
        assert test_log is not None
        assert test_log.resource_type == "test_resource"
        assert test_log.action_details["test"] == "data"

    def test_notification_integration(self, db_session, test_consumer):
        """测试通知系统集成"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 发送通知
        notification = registry.send_notification(
            consumer_id=test_consumer.consumer_id,
            notification_type="integration_test",
            title="Integration Test",
            content="This is an integration test notification",
            severity="info",
        )

        assert notification is not None
        assert notification.notification_id is not None
        assert notification.status == "pending"

        # 2. 验证通知存储
        stored_notification = (
            db_session.query(Notification)
            .filter(Notification.notification_id == notification.notification_id)
            .first()
        )

        assert stored_notification is not None
        assert stored_notification.title == "Integration Test"
        assert stored_notification.severity == "info"

        # 3. 测试通知状态更新
        stored_notification.mark_as_sent()
        db_session.commit()

        updated_notification = (
            db_session.query(Notification)
            .filter(Notification.notification_id == notification.notification_id)
            .first()
        )

        assert updated_notification.status == "sent"


class TestErrorHandlingAndRecovery:
    """测试错误处理和恢复机制"""

    def test_database_error_recovery(self, db_session, test_consumer):
        """测试数据库错误恢复"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 创建消息
        message = registry.record_message(
            consumer_id=test_consumer.consumer_id,
            message_data={
                "bot_id": "test_bot",
                "message_type": "text",
                "content": {"text": "Recovery test message"},
            },
        )

        message.message_id
        assert message.status == "pending"

        # 2. 模拟数据库错误：mark_as_sent 后 commit 失败
        with patch.object(db_session, "commit", side_effect=Exception("DB Error")):
            try:
                message.mark_as_sent()
                db_session.commit()
                assert False, "Should have raised exception"
            except Exception as e:
                assert "DB Error" in str(e)

        # 3. 验证错误恢复：rollback 不会崩溃
        db_session.rollback()

        # 4. 验证 rollback 后 session 仍然可用（能正常执行查询）
        count = db_session.query(SentMessage).count()
        assert count >= 0  # 能查询即说明 session 恢复正常

    def test_partial_failure_handling(self, db_session, test_consumer):
        """测试部分失败处理"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 创建多个消息
        messages = []
        for i in range(3):
            message = registry.record_message(
                consumer_id=test_consumer.consumer_id,
                message_data={
                    "bot_id": "test_bot",
                    "message_type": "text",
                    "content": {"text": f"Message {i}"},
                },
            )
            messages.append(message)

        db_session.commit()

        # 2. 模拟部分失败（只成功发送部分消息）
        success_count = 0
        for i, message in enumerate(messages):
            if i < 2:  # 前两个成功
                message.mark_as_sent()
                success_count += 1
            else:  # 第三个失败
                message.mark_as_failed("Simulated failure")

        db_session.commit()

        # 3. 验证结果
        sent_count = (
            db_session.query(SentMessage)
            .filter(
                SentMessage.status == "sent",
                SentMessage.consumer_id == test_consumer.consumer_id,
            )
            .count()
        )

        failed_count = (
            db_session.query(SentMessage)
            .filter(
                SentMessage.status == "failed",
                SentMessage.consumer_id == test_consumer.consumer_id,
            )
            .count()
        )

        assert sent_count == 2
        assert failed_count == 1


class TestPerformanceIntegration:
    """测试性能和负载集成"""

    def test_high_throughput_message_processing(self, db_session, test_consumer):
        """测试高吞吐量消息处理"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 批量创建消息
        start_time = datetime.utcnow()

        message_count = 100
        for i in range(message_count):
            message = registry.record_message(
                consumer_id=test_consumer.consumer_id,
                message_data={
                    "bot_id": "test_bot",
                    "message_type": "text",
                    "content": {"text": f"High throughput message {i}"},
                },
            )

            # 批量提交，每10条提交一次
            if i % 10 == 0:
                db_session.commit()

        db_session.commit()

        end_time = datetime.utcnow()
        processing_time = (end_time - start_time).total_seconds()

        # 2. 验证性能（应该在合理时间内完成）
        assert processing_time < 10.0  # 100条消息应该在10秒内完成

        # 3. 验证所有消息都已创建
        total_messages = (
            db_session.query(SentMessage)
            .filter(SentMessage.consumer_id == test_consumer.consumer_id)
            .count()
        )

        assert total_messages >= message_count

    def test_concurrent_consumer_operations(self, db_session):
        """测试并发消费端操作"""
        registry = ConsumerRegistry(db_session, SecurityManager(db_session))

        # 1. 创建多个消费端
        consumers = []
        for i in range(5):
            consumer = registry.register_consumer(
                name=f"Concurrent Consumer {i}",
                consumer_type="concurrent_test",
                owner_name=f"Owner {i}",
                owner_email=f"owner{i}@example.com",
                permissions=["send_message"],
            )
            consumers.append(consumer)

        db_session.commit()

        # 2. 并发操作（模拟）
        for consumer in consumers:
            # 每个消费端发送消息
            message = registry.record_message(
                consumer_id=consumer.consumer_id,
                message_data={
                    "bot_id": "test_bot",
                    "message_type": "text",
                    "content": {
                        "text": f"Concurrent consumer message from {consumer.name}"
                    },
                },
            )

            # 发送通知
            notification = registry.send_notification(
                consumer_id=consumer.consumer_id,
                notification_type="concurrent_test",
                title="Concurrent Test",
                content=f"Test notification for {consumer.name}",
                severity="info",
            )

        db_session.commit()

        # 3. 验证并发操作结果
        for consumer in consumers:
            # 验证消息
            messages = (
                db_session.query(SentMessage)
                .filter(SentMessage.consumer_id == consumer.consumer_id)
                .count()
            )
            assert messages == 1

            # 验证通知（register_consumer 自动发送 1 条注册通知 + 手动发送 1 条 = 2 条）
            notifications = (
                db_session.query(Notification)
                .filter(Notification.consumer_id == consumer.consumer_id)
                .count()
            )
            assert notifications == 2
