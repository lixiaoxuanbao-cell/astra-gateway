"""
ReceiverService 单元测试

测试接收服务管理器的核心功能：
- 单例模式
- 接收器注册/注销
- 启动/停止服务
- 健康检查
- 状态查询
"""

import threading
from unittest.mock import Mock

import pytest

from src.core.channels import ChannelCode
from src.services.channels.base.channel_adapter import ChannelReceiver
from src.services.receiver_service import ReceiverService, ReceiverStatus


class MockChannelReceiver(ChannelReceiver):
    """模拟接收器用于测试"""

    channel_code = ChannelCode.FEISHU

    def __init__(self, should_fail: bool = False):
        self.should_fail = should_fail
        self.started = False

    def start(self):
        if self.should_fail:
            raise RuntimeError("启动失败")
        self.started = True

    def stop(self):
        self.started = False

    def parse_message(self, raw_data):
        pass

    def health_check(self):
        return not self.should_fail and self.started

    def extract_session_id(self, raw_data):
        """Extract session ID from raw message data"""
        return None


@pytest.fixture(autouse=True)
def reset_singleton():
    """每个测试前重置单例，避免状态污染"""
    ReceiverService._instance = None
    ReceiverService._lock = threading.Lock()
    yield
    ReceiverService._instance = None


class TestReceiverService:
    """ReceiverService 测试类"""

    def test_singleton_pattern(self):
        """测试单例模式"""
        service1 = ReceiverService.get_instance()
        service2 = ReceiverService.get_instance()

        assert service1 is service2
        assert id(service1) == id(service2)

    def test_register_receiver(self):
        """测试注册接收器"""
        service = ReceiverService.get_instance()
        mock_receiver = Mock(spec=ChannelReceiver)
        mock_receiver.channel_code = ChannelCode.FEISHU

        service.register_receiver(ChannelCode.FEISHU, mock_receiver)

        assert ChannelCode.FEISHU in service.get_registered_channels()
        assert service.get_receiver(ChannelCode.FEISHU) is mock_receiver

    def test_register_invalid_receiver(self):
        """测试注册无效接收器"""
        service = ReceiverService.get_instance()

        with pytest.raises(TypeError):
            service.register_receiver(ChannelCode.FEISHU, "not_a_receiver")

    def test_unregister_receiver(self):
        """测试注销接收器"""
        service = ReceiverService.get_instance()
        mock_receiver = Mock(spec=ChannelReceiver)
        mock_receiver.channel_code = ChannelCode.FEISHU

        service.register_receiver(ChannelCode.FEISHU, mock_receiver)
        assert service.unregister_receiver(ChannelCode.FEISHU) is True
        assert ChannelCode.FEISHU not in service.get_registered_channels()

    def test_unregister_non_existent_receiver(self):
        """测试注销不存在的接收器"""
        service = ReceiverService.get_instance()

        assert service.unregister_receiver(ChannelCode.DINGTALK) is False

    def test_start_single_receiver(self):
        """测试启动单个接收器"""
        service = ReceiverService.get_instance()
        mock_receiver = MockChannelReceiver()

        service.register_receiver(ChannelCode.FEISHU, mock_receiver)
        result = service.start_receiver(ChannelCode.FEISHU)

        assert result is True
        assert mock_receiver.started is True
        status = service.get_receiver_status(ChannelCode.FEISHU)
        assert status.is_running is True

    def test_start_receiver_failure(self):
        """测试启动接收器失败"""
        service = ReceiverService.get_instance()
        mock_receiver = MockChannelReceiver(should_fail=True)

        service.register_receiver(ChannelCode.FEISHU, mock_receiver)
        result = service.start_receiver(ChannelCode.FEISHU)

        assert result is False
        status = service.get_receiver_status(ChannelCode.FEISHU)
        assert status.is_running is False
        assert status.error_message is not None

    def test_stop_receiver(self):
        """测试停止接收器"""
        service = ReceiverService.get_instance()
        mock_receiver = MockChannelReceiver()

        service.register_receiver(ChannelCode.FEISHU, mock_receiver)
        service.start_receiver(ChannelCode.FEISHU)
        result = service.stop_receiver(ChannelCode.FEISHU)

        assert result is True
        assert mock_receiver.started is False
        status = service.get_receiver_status(ChannelCode.FEISHU)
        assert status.is_running is False

    def test_start_all_receivers(self):
        """测试启动所有接收器"""
        service = ReceiverService.get_instance()

        feishu_receiver = MockChannelReceiver()
        dingtalk_receiver = MockChannelReceiver()
        dingtalk_receiver.channel_code = ChannelCode.DINGTALK

        service.register_receiver(ChannelCode.FEISHU, feishu_receiver)
        service.register_receiver(ChannelCode.DINGTALK, dingtalk_receiver)

        results = service.start_all()

        assert results[ChannelCode.FEISHU] is True
        assert results[ChannelCode.DINGTALK] is True
        assert service.is_running() is True
        assert service.has_running_receivers() is True

    def test_stop_all_receivers(self):
        """测试停止所有接收器"""
        service = ReceiverService.get_instance()

        feishu_receiver = MockChannelReceiver()
        dingtalk_receiver = MockChannelReceiver()
        dingtalk_receiver.channel_code = ChannelCode.DINGTALK

        service.register_receiver(ChannelCode.FEISHU, feishu_receiver)
        service.register_receiver(ChannelCode.DINGTALK, dingtalk_receiver)
        service.start_all()

        results = service.stop_all()

        assert results[ChannelCode.FEISHU] is True
        assert results[ChannelCode.DINGTALK] is True
        assert service.is_running() is False
        assert feishu_receiver.started is False
        assert dingtalk_receiver.started is False

    def test_health_check_single(self):
        """测试单个接收器健康检查"""
        service = ReceiverService.get_instance()
        mock_receiver = MockChannelReceiver()

        service.register_receiver(ChannelCode.FEISHU, mock_receiver)
        service.start_receiver(ChannelCode.FEISHU)

        result = service.health_check(ChannelCode.FEISHU)

        assert result["healthy"] is True
        assert result["channel_code"] == ChannelCode.FEISHU.value

    def test_health_check_all(self):
        """测试所有接收器健康检查"""
        service = ReceiverService.get_instance()

        feishu_receiver = MockChannelReceiver()
        dingtalk_receiver = MockChannelReceiver()
        dingtalk_receiver.channel_code = ChannelCode.DINGTALK

        service.register_receiver(ChannelCode.FEISHU, feishu_receiver)
        service.register_receiver(ChannelCode.DINGTALK, dingtalk_receiver)
        service.start_all()

        result = service.health_check()

        assert result["service_healthy"] is True
        assert result["total_count"] == 2
        assert result["running_count"] == 2
        assert result["healthy_count"] == 2

    def test_get_running_receivers(self):
        """测试获取运行中的接收器列表"""
        service = ReceiverService.get_instance()

        feishu_receiver = MockChannelReceiver()
        dingtalk_receiver = MockChannelReceiver()
        dingtalk_receiver.channel_code = ChannelCode.DINGTALK

        service.register_receiver(ChannelCode.FEISHU, feishu_receiver)
        service.register_receiver(ChannelCode.DINGTALK, dingtalk_receiver)

        service.start_receiver(ChannelCode.FEISHU)

        running = service.get_running_receivers()

        assert ChannelCode.FEISHU in running
        assert ChannelCode.DINGTALK not in running

    def test_get_all_status(self):
        """测试获取所有状态"""
        service = ReceiverService.get_instance()

        feishu_receiver = MockChannelReceiver()
        service.register_receiver(ChannelCode.FEISHU, feishu_receiver)
        service.start_all()

        status = service.get_all_status()

        assert status["service_running"] is True
        assert "started_at" in status
        assert ChannelCode.FEISHU.value in status["receivers"]
        assert status["summary"]["total"] == 1
        assert status["summary"]["running"] == 1

    def test_receiver_status_to_dict(self):
        """测试 ReceiverStatus 转换为字典"""
        mock_receiver = Mock(spec=ChannelReceiver)
        mock_receiver.channel_code = ChannelCode.FEISHU

        status = ReceiverStatus(
            channel_code=ChannelCode.FEISHU,
            receiver=mock_receiver,
            is_running=True,
            is_healthy=True,
        )

        result = status.to_dict()

        assert result["channel_code"] == ChannelCode.FEISHU.value
        assert result["channel_name"] == "feishu"
        assert result["display_name"] == "飞书"
        assert result["is_running"] is True
        assert result["is_healthy"] is True

    def test_get_receiver_count(self):
        """测试获取接收器数量"""
        service = ReceiverService.get_instance()

        assert service.get_receiver_count() == 0

        service.register_receiver(ChannelCode.FEISHU, Mock(spec=ChannelReceiver))
        service.register_receiver(ChannelCode.DINGTALK, Mock(spec=ChannelReceiver))

        assert service.get_receiver_count() == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
