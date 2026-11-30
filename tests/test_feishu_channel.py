"""飞书渠道单元测试模块"""

from unittest.mock import MagicMock, patch

import pytest

from src.services.channels.base.channel_sender import (
    MessageType,
    SendMessage,
    SendStatus,
)

# ---------------------------------------------------------------------------
#  Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_api_client():
    """创建 mock FeishuApiClient."""
    client = MagicMock()
    client.send_text.return_value = "msg_text_001"
    client.send_card.return_value = "msg_card_001"
    client.send_image.return_value = "msg_img_001"
    client.send_file.return_value = "msg_file_001"
    client.send_at_all.return_value = "msg_at_all_001"
    client.reply_message.return_value = "msg_reply_001"
    client.health_check.return_value = True
    client.get_status.return_value = {"healthy": True}
    return client


@pytest.fixture()
def sender(mock_api_client):
    """创建 FeishuSender 实例，注入 mock api_client."""
    with patch(
        "src.services.channels.feishu.sender.FeishuApiClient",
        return_value=mock_api_client,
    ):
        from src.services.channels.feishu.sender import FeishuSender

        instance = FeishuSender(
            app_id="test_app_id",
            app_secret="test_app_secret",
            chat_id="default_chat",
        )
    # 确保内部 _client 指向 mock
    instance._client = mock_api_client
    return instance


# ---------------------------------------------------------------------------
#  FeishuSender.send — 文本消息
# ---------------------------------------------------------------------------


def test_send_text_message_success(sender, mock_api_client):
    """发送文本消息成功时应返回 success SendResult."""
    message = SendMessage.text_message("hello", chat_id="chat_001")

    result = sender.send(message)

    assert result.success is True
    assert result.status == SendStatus.SUCCESS
    assert result.platform_message_id == "msg_text_001"
    mock_api_client.send_text.assert_called_once_with(
        text="hello",
        parent_id=None,
        chat_id="chat_001",
    )


def test_send_text_message_with_reply(sender, mock_api_client):
    """带 parent_id 的文本消息应调用 reply_message."""
    message = SendMessage.text_message(
        "reply content",
        chat_id="chat_001",
        parent_id="parent_msg_001",
    )

    result = sender.send(message)

    assert result.success is True
    mock_api_client.reply_message.assert_called_once_with(
        parent_id="parent_msg_001",
        content="reply content",
        msg_type="text",
        at_user_ids=None,
    )


# ---------------------------------------------------------------------------
#  FeishuSender.send — 卡片消息
# ---------------------------------------------------------------------------


def test_send_card_message_success(sender, mock_api_client):
    """发送卡片消息成功时应调用 send_card."""
    message = SendMessage.card_message(
        content="card body",
        title="Test Card",
        chat_id="chat_002",
    )

    result = sender.send(message)

    assert result.success is True
    assert result.platform_message_id == "msg_card_001"
    mock_api_client.send_card.assert_called_once()


# ---------------------------------------------------------------------------
#  FeishuSender.send — 无接收者
# ---------------------------------------------------------------------------


def test_send_silent_skip_when_no_receiver(sender, mock_api_client):
    """无 chat_id 和 open_id 时应静默跳过并返回成功."""
    # 构造无接收者的消息
    message = SendMessage(
        message_type=MessageType.TEXT,
        content="orphan message",
    )
    # 覆盖 sender 的默认 chat_id 以触发无接收者逻辑
    sender._chat_id = None

    result = sender.send(message)

    assert result.success is True
    assert result.platform_message_id == "silent_skip_no_target"
    # 不应调用任何实际发送方法
    mock_api_client.send_text.assert_not_called()
    mock_api_client.send_card.assert_not_called()


# ---------------------------------------------------------------------------
#  FeishuSender.send — 异常处理
# ---------------------------------------------------------------------------


def test_send_returns_failure_on_exception(sender, mock_api_client):
    """API 调用抛异常时应返回 failure SendResult."""
    mock_api_client.send_text.side_effect = ConnectionError("network down")

    message = SendMessage.text_message("boom", chat_id="chat_err")

    result = sender.send(message)

    assert result.success is False
    assert result.status == SendStatus.FAILED
    assert "network down" in result.error_message


def test_send_returns_failure_when_platform_id_none(sender, mock_api_client):
    """API 返回 None 时应返回 failure."""
    mock_api_client.send_text.return_value = None

    message = SendMessage.text_message("no id", chat_id="chat_nil")

    result = sender.send(message)

    assert result.success is False
    assert result.status == SendStatus.FAILED


# ---------------------------------------------------------------------------
#  FeishuSender.send — 文件类消息缺少 file_path
# ---------------------------------------------------------------------------


def test_send_image_without_file_path_returns_failure(sender, mock_api_client):
    """图片消息缺少 file_path 时应返回 failure."""
    # SendMessage 的 __post_init__ 会校验 IMAGE 必须有 file_path，
    # 所以我们直接构造一个绕过校验的 message mock
    message = MagicMock(spec=SendMessage)
    message.message_type = MessageType.IMAGE
    message.content = ""
    message.file_path = None
    message.chat_id = "chat_img"
    message.open_id = None
    message.parent_id = None
    message.options = {}
    message.get_receiver.return_value = ("chat_id", "chat_img")

    result = sender.send(message)

    assert result.success is False
    assert "file_path" in (result.error_message or "")


# ---------------------------------------------------------------------------
#  FeishuSender — 统计信息
# ---------------------------------------------------------------------------


def test_stats_increment_on_send(sender, mock_api_client):
    """每次发送应递增统计计数器."""
    message = SendMessage.text_message("count me", chat_id="chat_stats")

    sender.send(message)
    sender.send(message)

    assert sender._stats["total_count"] == 2
    assert sender._stats["success_count"] == 2
    assert sender._stats["failure_count"] == 0


# ---------------------------------------------------------------------------
#  FeishuSender — 健康检查 & 状态
# ---------------------------------------------------------------------------


def test_health_check_delegates_to_client(sender, mock_api_client):
    """health_check 应委托给 api_client."""
    assert sender.health_check() is True
    mock_api_client.health_check.assert_called_once()


def test_get_status_returns_channel_status(sender, mock_api_client):
    """get_status 应返回 ChannelStatus 对象."""
    status = sender.get_status()

    assert status.available is True
    assert status.healthy is True


def test_get_supported_message_types(sender):
    """应返回所有支持的消息类型."""
    types = sender.get_supported_message_types()

    assert "text" in types
    assert "card" in types
    assert "image" in types
    assert "file" in types


# ---------------------------------------------------------------------------
#  FeishuApiClient — 初始化校验
# ---------------------------------------------------------------------------


def test_api_client_rejects_empty_credentials():
    """空凭证应抛出 ValueError."""
    with patch("src.services.channels.feishu.token_manager.lark"):
        from src.services.channels.feishu.api_client import FeishuApiClient

        with pytest.raises(ValueError, match="不能为空"):
            FeishuApiClient(app_id="", app_secret="secret")

        with pytest.raises(ValueError, match="不能为空"):
            FeishuApiClient(app_id="app", app_secret="")


def test_send_card_message_with_reply_passes_title_and_status(sender, mock_api_client):
    """带 parent_id 的卡片回复应透传 title 和 status."""
    message = SendMessage.card_message(
        content="内容含 ⚠️ 报警符",
        title="💬 [Astra Gateway] 测试会话",
        chat_id="chat_123",
        parent_id="om_parent_999",
        status="blue",
    )

    result = sender.send(message)

    assert result.success is True
    mock_api_client.reply_message.assert_called_once_with(
        parent_id="om_parent_999",
        content="内容含 ⚠️ 报警符",
        msg_type="interactive",
        at_user_ids=None,
        title="💬 [Astra Gateway] 测试会话",
        status="blue",
    )


def test_build_card_body_preserves_custom_title():
    """_build_card_body 传入自定义 title 时绝不能被 System Alert 覆盖."""
    import json

    from src.services.channels.feishu.message_api import MessageApi

    body_str = MessageApi._build_card_body(
        content="这是正常回复，内容里哪怕带了 ⚠️ 符号",
        title="💬 [Astra Gateway] 测试会话",
        status="blue",
    )
    body = json.loads(body_str)
    assert body["header"]["title"]["content"] == "💬 [Astra Gateway] 测试会话"
    assert body["header"]["template"] == "primary"
