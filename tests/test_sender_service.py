"""SenderService 单元测试"""

from unittest.mock import MagicMock, Mock, patch

import pytest

from src.services.channels.base.channel_sender import (
    SendResult,
    SendStatus,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def reset_sender_service_singleton():
    """每个测试前重置 SenderService 单例状态"""
    from src.services import sender_service as mod

    # 重置类级单例
    mod.SenderService._instance = None
    # 重置模块级全局单例
    mod._sender_service = None
    yield
    # 测试后再次清理
    mod.SenderService._instance = None
    mod._sender_service = None


@pytest.fixture()
def mock_sender():
    """创建一个 mock ChannelSender"""
    sender = MagicMock()
    sender.channel_code = MagicMock()
    sender.channel_code.get_channel_name.return_value = "feishu"
    sender.channel_code.value = 1
    return sender


@pytest.fixture()
def service():
    """获取一个干净的 SenderService 实例"""
    from src.services.sender_service import SenderService

    return SenderService()


# ---------------------------------------------------------------------------
# 1. 单例模式
# ---------------------------------------------------------------------------


def test_singleton_returns_same_instance():
    """两次实例化 SenderService 应返回同一对象"""
    from src.services.sender_service import SenderService

    a = SenderService()
    b = SenderService()
    assert a is b


def test_get_sender_service_returns_singleton():
    """get_sender_service() 多次调用返回同一实例"""
    from src.services.sender_service import get_sender_service

    a = get_sender_service()
    b = get_sender_service()
    assert a is b


# ---------------------------------------------------------------------------
# 2. register_sender / get_sender
# ---------------------------------------------------------------------------


def test_register_then_get_sender(service, mock_sender):
    """注册发送器后 get_sender 能获取到"""
    service.register_sender("bot_a", mock_sender)
    result = service.get_sender("bot_a")
    assert result is mock_sender


def test_get_sender_returns_none_for_unknown(service):
    """未注册的 bot_id 且 DB 也无数据时返回 None"""
    with patch.object(service, "_try_load_sender_from_db", return_value=None):
        assert service.get_sender("nonexistent") is None


# ---------------------------------------------------------------------------
# 3. send_text 成功路径
# ---------------------------------------------------------------------------


@patch("src.services.sender_service.SenderService._resolve_chat_id")
def test_send_text_success(mock_resolve, service, mock_sender):
    """send_text 成功时返回 sender.send_text 的结果"""
    expected = SendResult.success_result("msg_001", "pm_001")
    mock_sender.send_text.return_value = expected
    mock_resolve.return_value = "chat_resolved"

    service.register_sender("bot_x", mock_sender)
    result = service.send_text("bot_x", "hello", chat_id="chat_1")

    assert result.success is True
    assert result.message_id == "msg_001"
    mock_sender.send_text.assert_called_once()


# ---------------------------------------------------------------------------
# 4. send_text 未找到 bot_id
# ---------------------------------------------------------------------------


def test_send_text_unknown_bot_returns_failure(service):
    """send_text 找不到 bot_id 时返回失败 SendResult"""
    with patch.object(service, "_try_load_sender_from_db", return_value=None):
        result = service.send_text("ghost_bot", "hello")

    assert result.success is False
    assert result.status == SendStatus.FAILED
    assert "ghost_bot" in result.error_message


# ---------------------------------------------------------------------------
# 5. initialize() — DB 有数据时不 fallback 到 config
# ---------------------------------------------------------------------------


@patch.object(
    __import__("src.services.sender_service", fromlist=["SenderService"]).SenderService,
    "_initialize_from_config",
)
@patch.object(
    __import__("src.services.sender_service", fromlist=["SenderService"]).SenderService,
    "_initialize_from_db",
    return_value=3,
)
def test_initialize_db_has_data_skips_config(mock_db, mock_cfg, service):
    """DB 返回 >0 时不调用 _initialize_from_config"""
    service.initialize()
    mock_db.assert_called_once()
    mock_cfg.assert_not_called()


# ---------------------------------------------------------------------------
# 6. initialize() — DB 无数据时 fallback 到 config
# ---------------------------------------------------------------------------


@patch.object(
    __import__("src.services.sender_service", fromlist=["SenderService"]).SenderService,
    "_initialize_from_config",
    return_value=2,
)
@patch.object(
    __import__("src.services.sender_service", fromlist=["SenderService"]).SenderService,
    "_initialize_from_db",
    return_value=0,
)
def test_initialize_db_empty_falls_back_to_config(mock_db, mock_cfg, service):
    """DB 返回 0 时 fallback 到 _initialize_from_config"""
    service.initialize()
    mock_db.assert_called_once()
    mock_cfg.assert_called_once()


# ---------------------------------------------------------------------------
# 7. _try_load_sender_from_db 动态加载
# ---------------------------------------------------------------------------


def test_try_load_sender_from_db_success(service):
    """_try_load_sender_from_db 成功时创建 sender 并注册"""
    fake_bot = MagicMock()
    fake_bot.default_chat_id = "oc_default"

    mock_bot_svc = MagicMock()
    mock_bot_svc.get_bot_credentials.return_value = ("app_123", "secret_456")
    mock_bot_svc.get_bot.return_value = fake_bot

    mock_db_ctx = MagicMock()
    mock_db_ctx.__enter__ = Mock(return_value=MagicMock())
    mock_db_ctx.__exit__ = Mock(return_value=False)

    fake_sender = MagicMock()

    with (
        patch(
            "src.services.bot_service.get_bot_service",
            return_value=mock_bot_svc,
        ),
        patch(
            "src.core.database.get_db_session",
            return_value=mock_db_ctx,
        ),
        patch(
            "src.services.channels.feishu.sender.FeishuSender",
            return_value=fake_sender,
        ),
        patch.object(service, "register_sender") as mock_register,
    ):
        result = service._try_load_sender_from_db("bot_dyn")

    assert result is fake_sender
    mock_register.assert_called_once_with("bot_dyn", fake_sender)


def test_try_load_sender_from_db_no_credentials(service):
    """凭证不足时返回 None"""
    mock_bot_svc = MagicMock()
    mock_bot_svc.get_bot_credentials.return_value = (None, None)

    mock_db_ctx = MagicMock()
    mock_db_ctx.__enter__ = Mock(return_value=MagicMock())
    mock_db_ctx.__exit__ = Mock(return_value=False)

    with (
        patch(
            "src.services.bot_service.get_bot_service",
            return_value=mock_bot_svc,
        ),
        patch(
            "src.core.database.get_db_session",
            return_value=mock_db_ctx,
        ),
    ):
        result = service._try_load_sender_from_db("bot_no_cred")

    assert result is None


def test_try_load_sender_from_db_exception_returns_none(service):
    """异常时返回 None 而非抛出"""
    with (
        patch(
            "src.services.bot_service.get_bot_service",
            side_effect=RuntimeError("db down"),
        ),
        patch(
            "src.core.database.get_db_session",
            side_effect=RuntimeError("db down"),
        ),
    ):
        result = service._try_load_sender_from_db("bot_err")

    assert result is None


# ---------------------------------------------------------------------------
# 8. list_bots
# ---------------------------------------------------------------------------


def test_list_bots(service, mock_sender):
    """list_bots 返回所有已注册 bot_id"""
    service.register_sender("alpha", mock_sender)
    service.register_sender("beta", mock_sender)
    bots = service.list_bots()
    assert set(bots) == {"alpha", "beta"}


# ---------------------------------------------------------------------------
# 9. send_card 未找到 bot_id
# ---------------------------------------------------------------------------


def test_send_card_unknown_bot_returns_failure(service):
    """send_card 找不到 bot_id 时返回失败"""
    with patch.object(service, "_try_load_sender_from_db", return_value=None):
        result = service.send_card("missing", "content", title="T")

    assert result.success is False
    assert "missing" in result.error_message
