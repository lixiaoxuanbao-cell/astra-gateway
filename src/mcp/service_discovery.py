"""
MCP Service Discovery for Astra Gateway
Provides service discovery and registration mechanisms
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from ..core.registry import ConsumerRegistry
from ..core.security import SecurityManager

logger = logging.getLogger(__name__)


@dataclass
class ServiceInfo:
    """服务信息"""

    service_id: str
    name: str
    description: str
    version: str
    endpoint: str
    capabilities: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    status: str = "active"  # active, inactive, maintenance
    registered_at: datetime = field(default_factory=datetime.utcnow)
    last_heartbeat: Optional[datetime] = None
    consumer_id: Optional[str] = None


class MCPServiceDiscovery:
    """MCP服务发现和管理"""

    def __init__(self, db_session):
        self.db = db_session
        self.registry = ConsumerRegistry(db_session, SecurityManager(db_session))
        self.services: Dict[str, ServiceInfo] = {}
        self.capability_index: Dict[str, List[str]] = {}  # 能力到服务ID的映射

    def register_service(
        self, service_info: Dict[str, Any], consumer_id: str
    ) -> ServiceInfo:
        """注册MCP服务"""
        try:
            # 验证消费端权限
            consumer = self.registry.get_consumer(consumer_id)
            if not consumer:
                raise ValueError(f"Consumer not found: {consumer_id}")

            if not consumer.has_permission("register_service"):
                raise ValueError(
                    f"Insufficient permissions for consumer: {consumer_id}"
                )

            # 创建服务信息
            service = ServiceInfo(
                service_id=service_info["service_id"],
                name=service_info["name"],
                description=service_info.get("description", ""),
                version=service_info.get("version", "1.0"),
                endpoint=service_info["endpoint"],
                capabilities=service_info.get("capabilities", []),
                metadata=service_info.get("metadata", {}),
                consumer_id=consumer_id,
            )

            # 注册服务
            self.services[service.service_id] = service

            # 更新能力索引
            for capability in service.capabilities:
                if capability not in self.capability_index:
                    self.capability_index[capability] = []
                if service.service_id not in self.capability_index[capability]:
                    self.capability_index[capability].append(service.service_id)

            # 记录审计日志
            self.registry._log_audit_event(
                consumer_id=consumer_id,
                action="service_registered",
                resource_type="mcp_service",
                resource_id=service.service_id,
                details={
                    "name": service.name,
                    "endpoint": service.endpoint,
                    "capabilities": service.capabilities,
                },
            )

            logger.info(
                f"MCP service registered: {service.service_id} by {consumer_id}"
            )

            # 发送服务注册通知
            self._notify_service_registration(service)

            return service

        except Exception as e:
            logger.error(f"Failed to register service: {e}")
            raise

    def unregister_service(self, service_id: str, consumer_id: str) -> bool:
        """注销MCP服务"""
        try:
            service = self.services.get(service_id)
            if not service:
                raise ValueError(f"Service not found: {service_id}")

            # 验证权限
            if service.consumer_id != consumer_id:
                raise ValueError("Permission denied: not service owner")

            # 从能力索引中移除
            for capability in service.capabilities:
                if capability in self.capability_index:
                    if service_id in self.capability_index[capability]:
                        self.capability_index[capability].remove(service_id)

            # 从服务列表中移除
            del self.services[service_id]

            # 记录审计日志
            self.registry._log_audit_event(
                consumer_id=consumer_id,
                action="service_unregistered",
                resource_type="mcp_service",
                resource_id=service_id,
            )

            logger.info(f"MCP service unregistered: {service_id}")
            return True

        except Exception as e:
            logger.error(f"Failed to unregister service: {e}")
            raise

    def discover_services(
        self, capability: Optional[str] = None, consumer_id: Optional[str] = None
    ) -> List[ServiceInfo]:
        """发现MCP服务"""
        try:
            if capability:
                # 按能力发现
                service_ids = self.capability_index.get(capability, [])
                services = [
                    self.services[sid] for sid in service_ids if sid in self.services
                ]
            elif consumer_id:
                # 按消费端发现
                services = [
                    service
                    for service in self.services.values()
                    if service.consumer_id == consumer_id
                ]
            else:
                # 返回所有活跃服务
                services = [
                    service
                    for service in self.services.values()
                    if service.status == "active"
                ]

            # 过滤活跃服务
            active_services = [
                service for service in services if service.status == "active"
            ]

            return active_services

        except Exception as e:
            logger.error(f"Failed to discover services: {e}")
            raise

    def get_service(self, service_id: str) -> Optional[ServiceInfo]:
        """获取指定服务"""
        service = self.services.get(service_id)
        if service and service.status == "active":
            return service
        return None

    def update_service_status(
        self, service_id: str, status: str, consumer_id: str
    ) -> bool:
        """更新服务状态"""
        try:
            service = self.services.get(service_id)
            if not service:
                raise ValueError(f"Service not found: {service_id}")

            # 验证权限
            if service.consumer_id != consumer_id:
                raise ValueError("Permission denied: not service owner")

            # 更新状态
            old_status = service.status
            service.status = status
            service.last_heartbeat = datetime.utcnow()

            # 记录审计日志
            self.registry._log_audit_event(
                consumer_id=consumer_id,
                action="service_status_updated",
                resource_type="mcp_service",
                resource_id=service_id,
                old_values={"status": old_status},
                new_values={"status": status},
            )

            logger.info(f"Service status updated: {service_id} -> {status}")
            return True

        except Exception as e:
            logger.error(f"Failed to update service status: {e}")
            raise

    def heartbeat(self, service_id: str, consumer_id: str) -> bool:
        """服务心跳"""
        try:
            service = self.services.get(service_id)
            if not service:
                raise ValueError(f"Service not found: {service_id}")

            # 验证权限
            if service.consumer_id != consumer_id:
                raise ValueError("Permission denied: not service owner")

            # 更新心跳时间
            service.last_heartbeat = datetime.utcnow()

            logger.debug(f"Service heartbeat: {service_id}")
            return True

        except Exception as e:
            logger.error(f"Failed to process heartbeat: {e}")
            raise

    def cleanup_inactive_services(self, timeout_minutes: int = 30):
        """清理不活跃的服务"""
        try:
            cutoff_time = datetime.utcnow() - timedelta(minutes=timeout_minutes)

            inactive_services = [
                service
                for service in self.services.values()
                if service.last_heartbeat and service.last_heartbeat < cutoff_time
            ]

            for service in inactive_services:
                logger.warning(f"Service inactive for too long: {service.service_id}")

                # 标记为不活跃
                service.status = "inactive"

                # 发送通知
                self.registry.send_notification(
                    consumer_id=service.consumer_id,
                    notification_type="service_monitoring",
                    title="服务不活跃警告",
                    content=f"您的MCP服务 '{service.name}' 已超过{timeout_minutes}分钟没有心跳。",
                    severity="warning",
                )

            logger.info(f"Cleaned up {len(inactive_services)} inactive services")

        except Exception as e:
            logger.error(f"Failed to cleanup inactive services: {e}")

    def get_service_capabilities(self, service_id: str) -> List[str]:
        """获取服务能力"""
        service = self.services.get(service_id)
        if service:
            return service.capabilities
        return []

    def search_services_by_capability(self, capability: str) -> List[ServiceInfo]:
        """按能力搜索服务"""
        return self.discover_services(capability=capability)

    def get_service_statistics(self) -> Dict[str, Any]:
        """获取服务统计信息"""
        total_services = len(self.services)
        active_services = len(
            [s for s in self.services.values() if s.status == "active"]
        )
        inactive_services = len(
            [s for s in self.services.values() if s.status == "inactive"]
        )
        maintenance_services = len(
            [s for s in self.services.values() if s.status == "maintenance"]
        )

        capabilities_count = {}
        for service in self.services.values():
            for capability in service.capabilities:
                capabilities_count[capability] = (
                    capabilities_count.get(capability, 0) + 1
                )

        return {
            "total_services": total_services,
            "active_services": active_services,
            "inactive_services": inactive_services,
            "maintenance_services": maintenance_services,
            "capabilities_distribution": capabilities_count,
            "last_updated": datetime.utcnow().isoformat(),
        }

    def export_service_registry(self) -> Dict[str, Any]:
        """导出服务注册表"""
        services_data = {}
        for service_id, service in self.services.items():
            services_data[service_id] = {
                "name": service.name,
                "description": service.description,
                "version": service.version,
                "endpoint": service.endpoint,
                "capabilities": service.capabilities,
                "metadata": service.metadata,
                "status": service.status,
                "registered_at": service.registered_at.isoformat(),
                "last_heartbeat": (
                    service.last_heartbeat.isoformat()
                    if service.last_heartbeat
                    else None
                ),
                "consumer_id": service.consumer_id,
            }

        return {
            "services": services_data,
            "exported_at": datetime.utcnow().isoformat(),
            "total_services": len(services_data),
        }

    def import_service_registry(self, registry_data: Dict[str, Any], consumer_id: str):
        """导入服务注册表"""
        try:
            services_data = registry_data.get("services", {})

            for service_id, service_data in services_data.items():
                # 创建服务信息
                service = ServiceInfo(
                    service_id=service_id,
                    name=service_data["name"],
                    description=service_data["description"],
                    version=service_data["version"],
                    endpoint=service_data["endpoint"],
                    capabilities=service_data["capabilities"],
                    metadata=service_data["metadata"],
                    status=service_data["status"],
                    consumer_id=consumer_id,
                )

                # 导入服务
                self.services[service_id] = service

                # 更新能力索引
                for capability in service.capabilities:
                    if capability not in self.capability_index:
                        self.capability_index[capability] = []
                    if service_id not in self.capability_index[capability]:
                        self.capability_index[capability].append(service_id)

            logger.info(f"Imported {len(services_data)} services")

        except Exception as e:
            logger.error(f"Failed to import service registry: {e}")
            raise

    def _notify_service_registration(self, service: ServiceInfo):
        """通知服务注册"""
        try:
            # 通知相关消费端有新服务可用
            # 这里可以实现更复杂的通知逻辑
            pass
        except Exception as e:
            logger.error(f"Failed to notify service registration: {e}")
