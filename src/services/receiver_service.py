"""
接收服务统一管理模块

提供对所有渠道接收服务的统一管理，包括启动、停止、健康检查和监控。

设计原则：
1. 单例模式：全局唯一实例管理所有接收服务
2. 统一接口：通过 ChannelReceiverFactory 创建和管理接收器
3. 健康监控：持续监控所有接收服务的健康状态
4. 动态管理：支持运行时添加/移除渠道
5. 优雅关闭：确保所有服务安全停止

使用示例：
    from src.services.receiver_service import ReceiverService

    # 获取单例实例
    service = ReceiverService.get_instance()

    # 启动所有接收服务
    await service.start_all()

    # 检查健康状态
    status = service.get_health_status()

    # 停止所有服务
    await service.stop_all()
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.core.channels import ChannelCode
from src.services.channels.base.channel_adapter import ChannelReceiver

logger = logging.getLogger(__name__)


@dataclass
class ReceiverStatus:
    """
    接收器状态数据类

    记录单个接收器的运行状态和健康信息。

    属性：
        channel_code: 渠道代码
        receiver: 接收器实例
        is_running: 是否正在运行
        is_healthy: 是否健康
        started_at: 启动时间
        last_health_check: 最后健康检查时间
        error_message: 错误消息（如果有）
    """

    channel_code: ChannelCode
    receiver: ChannelReceiver
    is_running: bool = False
    is_healthy: bool = True
    started_at: Optional[datetime] = None
    last_health_check: Optional[datetime] = None
    error_message: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "channel_code": self.channel_code.value,
            "channel_name": self.channel_code.get_channel_name(self.channel_code.value),
            "display_name": self.channel_code.get_display_name(),
            "is_running": self.is_running,
            "is_healthy": self.is_healthy,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_health_check": (
                self.last_health_check.isoformat() if self.last_health_check else None
            ),
            "error_message": self.error_message,
        }


class ReceiverService:
    """
    接收服务管理器（单例模式）

    统一管理所有渠道的接收服务，提供服务启动、停止、健康检查等功能。

    设计模式：
    - 单例模式：确保全局只有一个实例
    - 线程安全：使用线程锁保护共享状态
    - 观察者模式：支持状态变化回调（预留）

    使用方式：
        service = ReceiverService.get_instance()

        # 添加接收器
        service.register_receiver(
            ChannelCode.FEISHU,
            feishu_receiver
        )

        # 启动所有服务
        service.start_all()

        # 检查状态
        status = service.get_health_status()
    """

    _instance: Optional[ReceiverService] = None
    _lock: threading.Lock = threading.Lock()

    def __new__(cls) -> ReceiverService:
        """实现单例模式"""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        """初始化接收服务管理器"""
        if self._initialized:
            return

        # 接收器状态字典 {channel_code: ReceiverStatus}
        self._receivers: Dict[ChannelCode, ReceiverStatus] = {}

        # 服务级别状态
        self._is_running: bool = False
        self._started_at: Optional[datetime] = None

        # 配置
        self._auto_health_check: bool = True
        self._health_check_interval: int = 30  # 秒

        self._initialized = True
        logger.info("ReceiverService 初始化完成")

    @classmethod
    def get_instance(cls) -> ReceiverService:
        """
        获取单例实例

        返回：
            ReceiverService: 单例实例
        """
        return cls()

    def register_receiver(
        self, channel_code: ChannelCode, receiver: ChannelReceiver
    ) -> None:
        """
        注册接收器

        将接收器添加到管理列表中，但不会自动启动。

        参数：
            channel_code: 渠道代码
            receiver: 接收器实例

        抛出：
            ValueError: 如果渠道代码无效
            TypeError: 如果 receiver 不是 ChannelReceiver 实例
        """
        if not isinstance(receiver, ChannelReceiver):
            raise TypeError(
                f"receiver 必须是 ChannelReceiver 实例，"
                f"实际类型: {type(receiver).__name__}"
            )

        if channel_code in self._receivers:
            logger.warning(
                f"渠道 {channel_code.get_channel_name(channel_code.value)} "
                f"的接收器已存在，将被覆盖"
            )

        self._receivers[channel_code] = ReceiverStatus(
            channel_code=channel_code,
            receiver=receiver,
            is_running=False,
            is_healthy=True,
        )

        logger.info(
            f"注册接收器: {channel_code.get_display_name()} "
            f"({receiver.__class__.__name__})"
        )

    def unregister_receiver(self, channel_code: ChannelCode) -> bool:
        """
        注销接收器

        从管理列表中移除接收器。如果接收器正在运行，会先停止它。

        参数：
            channel_code: 渠道代码

        返回：
            bool: 是否成功注销
        """
        if channel_code not in self._receivers:
            logger.warning(
                f"渠道 {channel_code.get_channel_name(channel_code.value)} "
                f"的接收器不存在"
            )
            return False

        status = self._receivers[channel_code]

        # 如果正在运行，先停止
        if status.is_running:
            try:
                status.receiver.stop()
                logger.info(f"已停止接收器: {channel_code.get_display_name()}")
            except Exception as e:
                logger.error(
                    f"停止接收器时发生错误: {channel_code.get_display_name()}, "
                    f"错误: {e}"
                )

        del self._receivers[channel_code]
        logger.info(f"注销接收器: {channel_code.get_display_name()}")
        return True

    def start_receiver(self, channel_code: ChannelCode) -> bool:
        """
        启动单个接收器

        参数：
            channel_code: 渠道代码

        返回：
            bool: 是否成功启动
        """
        if channel_code not in self._receivers:
            logger.error(
                f"未找到渠道 {channel_code.get_channel_name(channel_code.value)} "
                f"的接收器"
            )
            return False

        status = self._receivers[channel_code]

        if status.is_running:
            logger.warning(f"接收器已在运行: {channel_code.get_display_name()}")
            return True

        try:
            status.receiver.start()
            status.is_running = True
            status.started_at = datetime.now()
            status.error_message = None

            logger.info(
                f"成功启动接收器: {channel_code.get_display_name()} "
                f"({status.receiver.__class__.__name__})"
            )
            return True

        except Exception as e:
            status.is_running = False
            status.error_message = str(e)
            logger.error(
                f"启动接收器失败: {channel_code.get_display_name()}, " f"错误: {e}",
                exc_info=True,
            )
            return False

    def stop_receiver(self, channel_code: ChannelCode) -> bool:
        """
        停止单个接收器

        参数：
            channel_code: 渠道代码

        返回：
            bool: 是否成功停止
        """
        if channel_code not in self._receivers:
            logger.error(
                f"未找到渠道 {channel_code.get_channel_name(channel_code.value)} "
                f"的接收器"
            )
            return False

        status = self._receivers[channel_code]

        if not status.is_running:
            logger.warning(f"接收器未在运行: {channel_code.get_display_name()}")
            return True

        try:
            status.receiver.stop()
            status.is_running = False
            status.started_at = None

            logger.info(f"成功停止接收器: {channel_code.get_display_name()}")
            return True

        except Exception as e:
            logger.error(
                f"停止接收器失败: {channel_code.get_display_name()}, " f"错误: {e}",
                exc_info=True,
            )
            return False

    def start_all(self) -> Dict[ChannelCode, bool]:
        """
        启动所有接收器

        返回：
            Dict[ChannelCode, bool]: 每个渠道的启动结果
        """
        if self._is_running:
            logger.warning("ReceiverService 已在运行")
            return {code: status.is_running for code, status in self._receivers.items()}

        results = {}

        for channel_code in self._receivers:
            results[channel_code] = self.start_receiver(channel_code)

        self._is_running = True
        self._started_at = datetime.now()

        success_count = sum(1 for v in results.values() if v)
        logger.info(
            f"ReceiverService 启动完成: {success_count}/{len(results)} 个接收器成功启动"
        )

        return results

    def stop_all(self) -> Dict[ChannelCode, bool]:
        """
        停止所有接收器

        返回：
            Dict[ChannelCode, bool]: 每个渠道的停止结果
        """
        if not self._is_running:
            logger.warning("ReceiverService 未在运行")
            return {code: True for code in self._receivers}

        results = {}

        # 按相反顺序停止（后进先出）
        for channel_code in reversed(list(self._receivers.keys())):
            results[channel_code] = self.stop_receiver(channel_code)

        self._is_running = False
        self._started_at = None

        success_count = sum(1 for v in results.values() if v)
        logger.info(
            f"ReceiverService 停止完成: {success_count}/{len(results)} 个接收器成功停止"
        )

        return results

    def health_check(
        self, channel_code: Optional[ChannelCode] = None
    ) -> Dict[str, Any]:
        """
        健康检查

        参数：
            channel_code: 可选，指定检查单个渠道

        返回：
            Dict[str, Any]: 健康检查结果
        """
        if channel_code:
            return self._check_single_receiver(channel_code)

        return self._check_all_receivers()

    def _check_single_receiver(self, channel_code: ChannelCode) -> Dict[str, Any]:
        """检查单个接收器健康状态"""
        if channel_code not in self._receivers:
            return {
                "healthy": False,
                "error": f"未找到渠道 {channel_code.value} 的接收器",
            }

        status = self._receivers[channel_code]

        try:
            is_healthy = status.receiver.health_check()
            status.is_healthy = is_healthy
            status.last_health_check = datetime.now()

            health_info = status.receiver.get_health_status()
            health_info["healthy"] = is_healthy

            return health_info

        except Exception as e:
            status.is_healthy = False
            status.error_message = str(e)
            logger.error(
                f"健康检查失败: {channel_code.get_display_name()}, " f"错误: {e}",
                exc_info=True,
            )
            return {
                "healthy": False,
                "error": str(e),
                "channel_code": channel_code.value,
            }

    def _check_all_receivers(self) -> Dict[str, Any]:
        """检查所有接收器健康状态"""
        results = {
            "service_healthy": True,
            "service_running": self._is_running,
            "started_at": self._started_at.isoformat() if self._started_at else None,
            "receivers": [],
            "total_count": len(self._receivers),
            "running_count": 0,
            "healthy_count": 0,
        }

        for channel_code, status in self._receivers.items():
            try:
                is_healthy = status.receiver.health_check()
                status.is_healthy = is_healthy
                status.last_health_check = datetime.now()

                if status.is_running:
                    results["running_count"] += 1
                if is_healthy:
                    results["healthy_count"] += 1
                else:
                    results["service_healthy"] = False

                receiver_info = status.receiver.get_health_status()
                receiver_info["is_running"] = status.is_running
                results["receivers"].append(receiver_info)

            except Exception as e:
                status.is_healthy = False
                status.error_message = str(e)
                results["service_healthy"] = False

                results["receivers"].append(
                    {
                        "healthy": False,
                        "error": str(e),
                        "channel_code": channel_code.value,
                    }
                )

        return results

    def get_health_status(self) -> Dict[str, Any]:
        """
        获取健康状态摘要

        返回：
            Dict[str, Any]: 健康状态摘要
        """
        return self.health_check()

    def get_running_receivers(self) -> List[ChannelCode]:
        """
        获取正在运行的接收器列表

        返回：
            List[ChannelCode]: 正在运行的渠道代码列表
        """
        return [code for code, status in self._receivers.items() if status.is_running]

    def get_registered_channels(self) -> List[ChannelCode]:
        """
        获取已注册的渠道列表

        返回：
            List[ChannelCode]: 已注册的渠道代码列表
        """
        return list(self._receivers.keys())

    def get_receiver_status(
        self, channel_code: ChannelCode
    ) -> Optional[ReceiverStatus]:
        """
        获取接收器状态

        参数：
            channel_code: 渠道代码

        返回：
            Optional[ReceiverStatus]: 接收器状态，如果不存在则返回 None
        """
        return self._receivers.get(channel_code)

    def get_all_status(self) -> Dict[str, Any]:
        """
        获取所有接收器的详细状态

        返回：
            Dict[str, Any]: 包含所有接收器状态的字典
        """
        return {
            "service_running": self._is_running,
            "started_at": self._started_at.isoformat() if self._started_at else None,
            "receivers": {
                code.value: status.to_dict() for code, status in self._receivers.items()
            },
            "summary": {
                "total": len(self._receivers),
                "running": sum(1 for s in self._receivers.values() if s.is_running),
                "healthy": sum(1 for s in self._receivers.values() if s.is_healthy),
            },
        }

    def is_running(self) -> bool:
        """
        检查服务是否正在运行

        返回：
            bool: 是否正在运行
        """
        return self._is_running

    def has_running_receivers(self) -> bool:
        """
        检查是否有正在运行的接收器

        返回：
            bool: 是否有正在运行的接收器
        """
        return any(status.is_running for status in self._receivers.values())

    def get_receiver(self, channel_code: ChannelCode) -> Optional[ChannelReceiver]:
        """
        获取接收器实例

        参数：
            channel_code: 渠道代码

        返回：
            Optional[ChannelReceiver]: 接收器实例，如果不存在则返回 None
        """
        status = self._receivers.get(channel_code)
        return status.receiver if status else None

    def get_receiver_count(self) -> int:
        """
        获取接收器数量

        返回：
            int: 接收器数量
        """
        return len(self._receivers)


# 便捷函数
def get_receiver_service() -> ReceiverService:
    """
    获取接收服务单例实例

    返回：
        ReceiverService: 单例实例
    """
    return ReceiverService.get_instance()
