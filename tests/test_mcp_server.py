"""
Tests for MCP Server implementation
Tests MCP server tools, stdio transport, and error handling
"""

import asyncio
from datetime import datetime
from unittest.mock import Mock, patch

import pytest

from src.core.registry import ConsumerRegistry
from src.core.security import SecurityManager
from src.mcp.mcp_server import (
    MCPContext,
    MCPServer,
    get_status,
    initialize_services,
    register_consumer,
    send_message,
)
from src.models.consumer import Consumer


def async_test(coro):
    """Decorator to run async tests in sync context"""

    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))

    return wrapper


@pytest.fixture
def mock_db_session():
    """Mock database session"""
    session = Mock()
    session.commit = Mock()
    session.rollback = Mock()
    session.add = Mock()
    session.query = Mock()
    return session


@pytest.fixture
def mock_consumer():
    """Mock consumer object"""
    consumer = Mock(spec=Consumer)
    consumer.consumer_id = "test-consumer-001"
    consumer.api_key = "test-api-key"
    consumer.api_secret = "test-api-secret"
    consumer.name = "Test Consumer"
    consumer.type = "test_type"
    consumer.status = "active"
    consumer.allowed_bots = ["nebula", "ops"]
    consumer.permissions = ["send_message", "read_messages"]
    consumer._plain_api_secret = "test-api-secret"
    consumer.can_capture_session = False
    consumer.to_dict = Mock(
        return_value={
            "consumer_id": "test-consumer-001",
            "api_key": "test-api-key",
            "name": "Test Consumer",
            "type": "test_type",
            "status": "active",
            "allowed_bots": ["nebula", "ops"],
            "permissions": ["send_message", "read_messages"],
        }
    )
    return consumer


@pytest.fixture
def mock_registry(mock_db_session, mock_consumer):
    """Mock consumer registry"""
    registry = Mock(spec=ConsumerRegistry)
    registry.db = mock_db_session

    # Setup register_consumer mock
    registry.register_consumer = Mock(return_value=mock_consumer)

    # Setup authenticate_consumer mock
    registry.authenticate_consumer = Mock(return_value=mock_consumer)

    # Setup validate_consumer_access mock
    registry.validate_consumer_access = Mock(return_value=True)

    # Setup record_message mock
    mock_message = Mock()
    mock_message.message_id = "msg-001"
    mock_message.status = "sent"
    mock_message.sent_at = datetime.now()
    mock_message.mark_as_sent = Mock()
    mock_message.mark_as_failed = Mock()
    mock_message.raw_content = None
    registry.record_message = Mock(return_value=mock_message)

    # Setup get_consumer mock
    registry.get_consumer = Mock(return_value=mock_consumer)

    # Setup get_consumer_stats mock
    registry.get_consumer_stats = Mock(
        return_value={
            "total_messages": 100,
            "sent_messages": 95,
            "failed_messages": 5,
            "total_notifications": 10,
            "last_accessed_at": "2025-01-01T00:00:00",
            "success_rate": 0.95,
        }
    )

    return registry


@pytest.fixture
def mock_security():
    """Mock security manager"""
    security = Mock(spec=SecurityManager)
    return security


@pytest.fixture
def mcp_ctx(mock_db_session, mock_registry, mock_security):
    """Build an MCPContext from mock fixtures"""
    return MCPContext(
        db_session=mock_db_session,
        registry=mock_registry,
        security=mock_security,
    )


class TestMCPServerInitialization:
    """Tests for MCP server initialization"""

    @patch("src.mcp.mcp_server.get_sender_service")
    @patch("src.mcp.mcp_server.get_db_session")
    @patch("src.mcp.mcp_server.SecurityManager")
    @patch("src.mcp.mcp_server.ConsumerRegistry")
    def test_initialize_services(
        self, mock_registry_cls, mock_security_cls, mock_get_db, mock_get_sender
    ):
        """Test service initialization returns MCPContext"""
        import src.mcp.mcp_server as mcp_mod

        mcp_mod._cached_ctx = None

        mock_db = Mock()
        mock_get_db.return_value = mock_db

        mock_security = Mock()
        mock_security_cls.return_value = mock_security

        mock_registry = Mock()
        mock_registry_cls.return_value = mock_registry

        mock_sender = Mock()
        mock_get_sender.return_value = mock_sender

        ctx = initialize_services()

        assert isinstance(ctx, MCPContext)
        assert ctx.registry is not None
        assert ctx.security is not None
        assert ctx.db_session is not None
        mock_get_db.assert_called_once()
        mock_security_cls.assert_called_once_with(mock_db)
        mock_registry_cls.assert_called_once_with(mock_db, mock_security)

        # Cleanup cached context after test
        mcp_mod._cached_ctx = None


class TestRegisterConsumerTool:
    """Tests for register_consumer tool"""

    def test_register_consumer_success(self, mcp_ctx):
        """Test successful consumer registration"""
        args = {
            "name": "test-consumer",
            "type": "test_type",
            "owner_name": "Test Owner",
            "owner_email": "test@example.com",
            "description": "Test consumer",
            "allowed_bots": ["nebula"],
            "permissions": ["send_message"],
        }

        result = asyncio.run(register_consumer(mcp_ctx, args))

        assert result["success"] is True
        assert result["consumer_id"] == "test-consumer-001"
        assert "api_key" in result
        assert "api_secret" in result
        mcp_ctx.registry.register_consumer.assert_called_once()

    def test_register_consumer_missing_required_fields(self, mcp_ctx):
        """Test registration with missing required fields"""
        mcp_ctx.registry.register_consumer.side_effect = ValueError("Name is required")

        args = {
            "name": "",  # Empty name will trigger validation error in register_consumer
            "type": "test_type",
            "owner_name": "Test Owner",
            "owner_email": "test@example.com",
        }

        with pytest.raises(ValueError, match="Name is required"):
            asyncio.run(register_consumer(mcp_ctx, args))


class TestSendMessageTool:
    """Tests for send_message tool"""

    @patch("src.mcp.mcp_server.MessageDispatcher")
    def test_send_message_success(self, mock_dispatcher_cls, mcp_ctx):
        """Test successful message sending"""
        # Setup dispatcher mock
        mock_dispatch_result = Mock()
        mock_dispatch_result.is_idempotent_duplicate = False
        mock_dispatch_result.message_id = "msg-001"
        mock_dispatch_result.platform_message_id = "plat-msg-001"
        mock_dispatcher_cls.return_value.dispatch.return_value = mock_dispatch_result

        args = {
            "api_key": "test-api-key",
            "api_secret": "test-api-secret",
            "bot_id": "nebula",
            "message_type": "text",
            "content": "Hello, World!",
        }

        result = asyncio.run(send_message(mcp_ctx, args))

        assert result["success"] is True
        assert result["message_id"] == "msg-001"
        assert result["status"] == "sent"
        mcp_ctx.registry.authenticate_consumer.assert_called_once_with(
            "test-api-key", "test-api-secret"
        )
        mcp_ctx.registry.validate_consumer_access.assert_called_once()

    def test_send_message_invalid_credentials(self, mcp_ctx):
        """Test message sending with invalid credentials"""
        mcp_ctx.registry.authenticate_consumer.return_value = None

        args = {
            "api_key": "invalid-key",
            "api_secret": "invalid-secret",
            "bot_id": "nebula",
            "message_type": "text",
            "content": "Test",
        }

        with pytest.raises(ValueError, match="Invalid API credentials"):
            asyncio.run(send_message(mcp_ctx, args))

    def test_send_message_access_denied(self, mcp_ctx):
        """Test message sending with insufficient permissions"""
        mcp_ctx.registry.validate_consumer_access.return_value = False

        args = {
            "api_key": "test-api-key",
            "api_secret": "test-api-secret",
            "bot_id": "forbidden-bot",
            "message_type": "text",
            "content": "Test",
        }

        with pytest.raises(ValueError, match="Permission Denied"):
            asyncio.run(send_message(mcp_ctx, args))


class TestGetStatusTool:
    """Tests for get_status tool"""

    def test_get_status_success(self, mcp_ctx):
        """Test getting overall gateway status"""
        with patch("src.core.auth.get_admin_token", return_value="admin-secret-token"):
            # Mock query().scalar() chain on the db_session inside ctx
            mock_scalar = Mock(return_value=10)
            mock_query = Mock()
            mock_query.scalar = mock_scalar
            mcp_ctx.db_session.query.return_value = mock_query

            args = {"admin_token": "admin-secret-token"}

            result = asyncio.run(get_status(mcp_ctx, args))

            assert result["status"] == "Running"
            assert "stats" in result
            assert "total_consumers" in result["stats"]
            assert "total_messages" in result["stats"]

    def test_get_status_invalid_token(self, mcp_ctx):
        """Test getting status with invalid admin token"""
        with patch("src.core.auth.get_admin_token", return_value="correct-token"):
            args = {"admin_token": "invalid-token"}

            with pytest.raises(ValueError, match="Unauthorized"):
                asyncio.run(get_status(mcp_ctx, args))


class TestMCPToolsIntegration:
    """Integration tests for MCP tools"""

    def test_tool_list(self, mcp_ctx):
        """Test that tools are properly defined"""
        server = MCPServer(ctx=mcp_ctx)
        tools = server.tools

        assert "register_consumer" in tools
        assert "send_message" in tools
        assert "get_status" in tools
        assert "publish_doc" in tools

    def test_tool_schemas(self, mcp_ctx):
        """Test that tool schemas are valid"""
        server = MCPServer(ctx=mcp_ctx)

        for tool_name, tool in server.tools.items():
            assert tool["name"] is not None
            assert tool["description"] is not None
            assert tool["inputSchema"] is not None
            assert "type" in tool["inputSchema"]
            assert tool["inputSchema"]["type"] == "object"

            # Check that required fields are specified
            if "required" in tool["inputSchema"]:
                assert isinstance(tool["inputSchema"]["required"], list)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
