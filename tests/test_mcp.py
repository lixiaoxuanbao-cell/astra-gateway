"""
Test suite for MCP service discovery functionality
"""

from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import pytest

# Import models first

# Import MCP modules with patches to avoid dependency issues
with (
    patch("src.core.security.SecurityManager"),
    patch("src.core.registry.ConsumerRegistry"),
):
    from src.mcp.service_discovery import MCPServiceDiscovery, ServiceInfo

# Import registry and security with patches
with patch("src.core.security.SecurityManager"):
    pass


class TestServiceInfo:
    """Test ServiceInfo dataclass"""

    def test_service_info_creation(self):
        """Test creating ServiceInfo instance"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            capabilities=["capability1", "capability2"],
            metadata={"key": "value"},
        )

        assert service.service_id == "test_service"
        assert service.name == "Test Service"
        assert service.status == "active"
        assert len(service.capabilities) == 2
        assert service.metadata["key"] == "value"
        assert isinstance(service.registered_at, datetime)

    def test_service_info_defaults(self):
        """Test ServiceInfo default values"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
        )

        assert service.capabilities == []
        assert service.metadata == {}
        assert service.status == "active"
        assert service.last_heartbeat is None
        assert service.consumer_id is None


class TestMCPServiceDiscovery:
    """Test MCPServiceDiscovery functionality"""

    def setup_method(self):
        """Setup for each test"""
        self.mock_db = Mock()
        self.mock_registry = Mock()
        self.mock_security = Mock()

        # Create service discovery instance
        self.service_discovery = MCPServiceDiscovery(self.mock_db)
        self.service_discovery.registry = self.mock_registry

    def test_initialization(self):
        """Test service discovery initialization"""
        assert self.service_discovery.db == self.mock_db
        assert self.service_discovery.registry is not None
        assert self.service_discovery.services == {}
        assert self.service_discovery.capability_index == {}

    def test_register_service_success(self):
        """Test successful service registration"""
        # Mock consumer and permissions
        mock_consumer = Mock()
        mock_consumer.has_permission.return_value = True
        self.mock_registry.get_consumer.return_value = mock_consumer

        service_info = {
            "service_id": "test_service",
            "name": "Test Service",
            "description": "A test service",
            "version": "1.0",
            "endpoint": "https://example.com/api",
            "capabilities": ["capability1", "capability2"],
        }

        result = self.service_discovery.register_service(service_info, "consumer_123")

        assert result.service_id == "test_service"
        assert result.name == "Test Service"
        assert len(result.capabilities) == 2
        assert "test_service" in self.service_discovery.services
        assert "capability1" in self.service_discovery.capability_index
        assert "capability2" in self.service_discovery.capability_index

    def test_register_service_consumer_not_found(self):
        """Test service registration with non-existent consumer"""
        self.mock_registry.get_consumer.return_value = None

        service_info = {
            "service_id": "test_service",
            "name": "Test Service",
            "description": "A test service",
            "version": "1.0",
            "endpoint": "https://example.com/api",
        }

        with pytest.raises(ValueError, match="Consumer not found"):
            self.service_discovery.register_service(service_info, "invalid_consumer")

    def test_register_service_insufficient_permissions(self):
        """Test service registration with insufficient permissions"""
        mock_consumer = Mock()
        mock_consumer.has_permission.return_value = False
        self.mock_registry.get_consumer.return_value = mock_consumer

        service_info = {
            "service_id": "test_service",
            "name": "Test Service",
            "description": "A test service",
            "version": "1.0",
            "endpoint": "https://example.com/api",
        }

        with pytest.raises(ValueError, match="Insufficient permissions"):
            self.service_discovery.register_service(service_info, "consumer_123")

    def test_unregister_service_success(self):
        """Test successful service unregistration"""
        # First register a service
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            capabilities=["capability1"],
            consumer_id="consumer_123",
        )
        self.service_discovery.services["test_service"] = service
        self.service_discovery.capability_index["capability1"] = ["test_service"]

        result = self.service_discovery.unregister_service(
            "test_service", "consumer_123"
        )

        assert result is True
        assert "test_service" not in self.service_discovery.services
        assert (
            "test_service" not in self.service_discovery.capability_index["capability1"]
        )

    def test_unregister_service_not_found(self):
        """Test unregistering non-existent service"""
        with pytest.raises(ValueError, match="Service not found"):
            self.service_discovery.unregister_service("non_existent", "consumer_123")

    def test_unregister_service_permission_denied(self):
        """Test unregistering service without permission"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            consumer_id="consumer_123",
        )
        self.service_discovery.services["test_service"] = service

        with pytest.raises(ValueError, match="Permission denied"):
            self.service_discovery.unregister_service(
                "test_service", "different_consumer"
            )

    def test_discover_services_all_active(self):
        """Test discovering all active services"""
        # Add some services
        service1 = ServiceInfo(
            service_id="service1",
            name="Service 1",
            description="First service",
            version="1.0",
            endpoint="https://example.com/api1",
            status="active",
        )
        service2 = ServiceInfo(
            service_id="service2",
            name="Service 2",
            description="Second service",
            version="1.0",
            endpoint="https://example.com/api2",
            status="inactive",
        )

        self.service_discovery.services["service1"] = service1
        self.service_discovery.services["service2"] = service2

        results = self.service_discovery.discover_services()

        assert len(results) == 1
        assert results[0].service_id == "service1"

    def test_discover_services_by_capability(self):
        """Test discovering services by capability"""
        # Add services with capabilities
        service1 = ServiceInfo(
            service_id="service1",
            name="Service 1",
            description="First service",
            version="1.0",
            endpoint="https://example.com/api1",
            capabilities=["capability1", "capability2"],
            status="active",
        )
        service2 = ServiceInfo(
            service_id="service2",
            name="Service 2",
            description="Second service",
            version="1.0",
            endpoint="https://example.com/api2",
            capabilities=["capability1"],
            status="active",
        )

        self.service_discovery.services["service1"] = service1
        self.service_discovery.services["service2"] = service2
        self.service_discovery.capability_index["capability1"] = [
            "service1",
            "service2",
        ]
        self.service_discovery.capability_index["capability2"] = ["service1"]

        results = self.service_discovery.discover_services(capability="capability2")

        assert len(results) == 1
        assert results[0].service_id == "service1"

    def test_discover_services_by_consumer(self):
        """Test discovering services by consumer"""
        # Add services with different consumers
        service1 = ServiceInfo(
            service_id="service1",
            name="Service 1",
            description="First service",
            version="1.0",
            endpoint="https://example.com/api1",
            consumer_id="consumer_123",
            status="active",
        )
        service2 = ServiceInfo(
            service_id="service2",
            name="Service 2",
            description="Second service",
            version="1.0",
            endpoint="https://example.com/api2",
            consumer_id="consumer_456",
            status="active",
        )

        self.service_discovery.services["service1"] = service1
        self.service_discovery.services["service2"] = service2

        results = self.service_discovery.discover_services(consumer_id="consumer_123")

        assert len(results) == 1
        assert results[0].service_id == "service1"

    def test_get_service_success(self):
        """Test getting active service"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            status="active",
        )
        self.service_discovery.services["test_service"] = service

        result = self.service_discovery.get_service("test_service")

        assert result is not None
        assert result.service_id == "test_service"

    def test_get_service_inactive(self):
        """Test getting inactive service"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            status="inactive",
        )
        self.service_discovery.services["test_service"] = service

        result = self.service_discovery.get_service("test_service")

        assert result is None

    def test_update_service_status_success(self):
        """Test updating service status"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            consumer_id="consumer_123",
            status="active",
        )
        self.service_discovery.services["test_service"] = service

        result = self.service_discovery.update_service_status(
            "test_service", "maintenance", "consumer_123"
        )

        assert result is True
        assert service.status == "maintenance"
        assert service.last_heartbeat is not None

    def test_update_service_status_permission_denied(self):
        """Test updating service status without permission"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            consumer_id="consumer_123",
            status="active",
        )
        self.service_discovery.services["test_service"] = service

        with pytest.raises(ValueError, match="Permission denied"):
            self.service_discovery.update_service_status(
                "test_service", "maintenance", "different_consumer"
            )

    def test_heartbeat_success(self):
        """Test service heartbeat"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            consumer_id="consumer_123",
        )
        self.service_discovery.services["test_service"] = service

        result = self.service_discovery.heartbeat("test_service", "consumer_123")

        assert result is True
        assert service.last_heartbeat is not None

    def test_heartbeat_permission_denied(self):
        """Test heartbeat without permission"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            consumer_id="consumer_123",
        )
        self.service_discovery.services["test_service"] = service

        with pytest.raises(ValueError, match="Permission denied"):
            self.service_discovery.heartbeat("test_service", "different_consumer")

    def test_cleanup_inactive_services(self):
        """Test cleanup of inactive services"""
        # Create services with old heartbeats
        old_time = datetime.utcnow() - timedelta(minutes=35)

        service1 = ServiceInfo(
            service_id="service1",
            name="Service 1",
            description="First service",
            version="1.0",
            endpoint="https://example.com/api1",
            consumer_id="consumer_123",
            status="active",
            last_heartbeat=old_time,
        )

        service2 = ServiceInfo(
            service_id="service2",
            name="Service 2",
            description="Second service",
            version="1.0",
            endpoint="https://example.com/api2",
            consumer_id="consumer_123",
            status="active",
            last_heartbeat=datetime.utcnow(),  # Recent heartbeat
        )

        self.service_discovery.services["service1"] = service1
        self.service_discovery.services["service2"] = service2

        self.service_discovery.cleanup_inactive_services(timeout_minutes=30)

        assert service1.status == "inactive"
        assert service2.status == "active"

    def test_get_service_capabilities(self):
        """Test getting service capabilities"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            capabilities=["capability1", "capability2"],
        )
        self.service_discovery.services["test_service"] = service

        capabilities = self.service_discovery.get_service_capabilities("test_service")

        assert len(capabilities) == 2
        assert "capability1" in capabilities
        assert "capability2" in capabilities

    def test_get_service_capabilities_non_existent(self):
        """Test getting capabilities for non-existent service"""
        capabilities = self.service_discovery.get_service_capabilities("non_existent")

        assert capabilities == []

    def test_search_services_by_capability(self):
        """Test searching services by capability"""
        # This should delegate to discover_services
        with patch.object(self.service_discovery, "discover_services") as mock_discover:
            mock_discover.return_value = []

            results = self.service_discovery.search_services_by_capability(
                "test_capability"
            )

            mock_discover.assert_called_once_with(capability="test_capability")
            assert results == []

    def test_get_service_statistics(self):
        """Test getting service statistics"""
        # Add services with different statuses
        service1 = ServiceInfo(
            service_id="service1",
            name="Service 1",
            description="First service",
            version="1.0",
            endpoint="https://example.com/api1",
            capabilities=["capability1"],
            status="active",
        )

        service2 = ServiceInfo(
            service_id="service2",
            name="Service 2",
            description="Second service",
            version="1.0",
            endpoint="https://example.com/api2",
            capabilities=["capability1", "capability2"],
            status="inactive",
        )

        service3 = ServiceInfo(
            service_id="service3",
            name="Service 3",
            description="Third service",
            version="1.0",
            endpoint="https://example.com/api3",
            capabilities=["capability2"],
            status="maintenance",
        )

        self.service_discovery.services["service1"] = service1
        self.service_discovery.services["service2"] = service2
        self.service_discovery.services["service3"] = service3

        stats = self.service_discovery.get_service_statistics()

        assert stats["total_services"] == 3
        assert stats["active_services"] == 1
        assert stats["inactive_services"] == 1
        assert stats["maintenance_services"] == 1
        assert stats["capabilities_distribution"]["capability1"] == 2
        assert stats["capabilities_distribution"]["capability2"] == 2
        assert "last_updated" in stats

    def test_export_service_registry(self):
        """Test exporting service registry"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            capabilities=["capability1"],
            metadata={"key": "value"},
            consumer_id="consumer_123",
            last_heartbeat=datetime.utcnow(),
        )
        self.service_discovery.services["test_service"] = service

        exported = self.service_discovery.export_service_registry()

        assert "services" in exported
        assert "exported_at" in exported
        assert exported["total_services"] == 1
        assert "test_service" in exported["services"]

        service_data = exported["services"]["test_service"]
        assert service_data["name"] == "Test Service"
        assert service_data["capabilities"] == ["capability1"]
        assert service_data["consumer_id"] == "consumer_123"

    def test_import_service_registry(self):
        """Test importing service registry"""
        registry_data = {
            "services": {
                "imported_service": {
                    "name": "Imported Service",
                    "description": "An imported service",
                    "version": "1.0",
                    "endpoint": "https://imported.com/api",
                    "capabilities": ["imported_capability"],
                    "metadata": {"imported": True},
                    "status": "active",
                }
            }
        }

        self.service_discovery.import_service_registry(
            registry_data, "importer_consumer"
        )

        assert "imported_service" in self.service_discovery.services
        service = self.service_discovery.services["imported_service"]
        assert service.name == "Imported Service"
        assert "imported_capability" in service.capabilities
        assert service.consumer_id == "importer_consumer"
        assert "imported_capability" in self.service_discovery.capability_index


class TestMCPIntegration:
    """Integration tests for MCP service discovery"""

    def test_service_discovery_initialization(self):
        """Test service discovery can be initialized without errors"""
        service_discovery = MCPServiceDiscovery(Mock())

        assert service_discovery is not None
        assert len(service_discovery.services) == 0

    def test_service_info_structure(self):
        """Test ServiceInfo has expected structure"""
        service = ServiceInfo(
            service_id="test_service",
            name="Test Service",
            description="A test service",
            version="1.0",
            endpoint="https://example.com/api",
            capabilities=["capability1", "capability2"],
            consumer_id="test_consumer",
        )

        assert service.service_id == "test_service"
        assert len(service.capabilities) == 2
        assert service.consumer_id == "test_consumer"
