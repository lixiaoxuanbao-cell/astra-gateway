"""MessageDispatcher 单元测试"""

import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from src.services.dispatch_errors import (
    ContentTooLargeError,
    DeliveryError,
    InvalidMessageTypeError,
)
from src.services.message_dispatcher import (
    _MAX_CONTENT_SIZE,
    DispatchRequest,
    DispatchResult,
    DispatchSource,
    MessageDispatcher,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_registry():
    registry = MagicMock()
    record = MagicMock()
    record.message_id = "msg_001"
    record.status = "sent"
    record.sent_at = datetime(2026, 1, 1)
    registry.record_message.return_value = record
    return registry


@pytest.fixture()
def mock_security():
    sec = MagicMock()
    sec.sanitize_input.side_effect = lambda x: x  # passthrough
    return sec


@pytest.fixture()
def mock_db():
    return MagicMock()


@pytest.fixture()
def dispatcher(mock_registry, mock_security, mock_db):
    return MessageDispatcher(mock_registry, mock_security, mock_db)


def _make_request(**overrides):
    """构造 DispatchRequest 的辅助函数"""
    defaults = {
        "bot_id": "test_bot",
        "message_type": "text",
        "content": "hello",
        "consumer_id": "consumer_1",
        "source": DispatchSource.REST_API,
    }
    defaults.update(overrides)
    return DispatchRequest(**defaults)


# ---------------------------------------------------------------------------
# 1. dispatch 成功路径 (text)
# ---------------------------------------------------------------------------


@patch("src.services.message_dispatcher.get_sender_service")
def test_dispatch_text_success(mock_get_svc, dispatcher, mock_registry, mock_db):
    """text 消息完整分发成功"""
    send_result = MagicMock()
    send_result.success = True
    send_result.platform_message_id = "pm_001"

    mock_sender_svc = MagicMock()
    mock_sender_svc.send_text.return_value = send_result
    mock_get_svc.return_value = mock_sender_svc

    request = _make_request(enable_idempotency=False)
    result = dispatcher.dispatch(request)

    assert result.success is True
    assert result.message_id == "msg_001"
    mock_registry.record_message.assert_called_once()
    mock_db.commit.assert_called()


# ---------------------------------------------------------------------------
# 2. dispatch 成功路径 (card)
# ---------------------------------------------------------------------------


@patch("src.services.message_dispatcher.get_sender_service")
def test_dispatch_card_success(mock_get_svc, dispatcher):
    """card 消息分发成功，JSON content 被解析"""
    send_result = MagicMock(success=True, platform_message_id="pm_c")
    mock_sender_svc = MagicMock()
    mock_sender_svc.send_card.return_value = send_result
    mock_get_svc.return_value = mock_sender_svc

    card_json = json.dumps({"title": "T", "content": "Body"})
    request = _make_request(
        message_type="card",
        content=card_json,
        enable_idempotency=False,
    )
    result = dispatcher.dispatch(request)

    assert result.success is True
    mock_sender_svc.send_card.assert_called_once()


# ---------------------------------------------------------------------------
# 3. 内容大小校验
# ---------------------------------------------------------------------------


def test_validate_content_size_raises_on_oversized(dispatcher):
    """超过 1 MB 的内容应抛出 ContentTooLargeError"""
    huge = "x" * (_MAX_CONTENT_SIZE + 1)
    with pytest.raises(ContentTooLargeError):
        dispatcher._validate_content_size(huge)


def test_validate_content_size_passes_normal(dispatcher):
    """正常大小内容不抛异常"""
    dispatcher._validate_content_size("short text")


# ---------------------------------------------------------------------------
# 4. 不支持的消息类型
# ---------------------------------------------------------------------------


@patch("src.services.message_dispatcher.get_sender_service")
def test_dispatch_invalid_message_type(mock_get_svc, dispatcher):
    """不支持的消息类型抛出 InvalidMessageTypeError"""
    mock_get_svc.return_value = MagicMock()

    request = _make_request(
        message_type="unknown_type",
        enable_idempotency=False,
    )
    with pytest.raises(InvalidMessageTypeError):
        dispatcher.dispatch(request)


# ---------------------------------------------------------------------------
# 5. 投递失败抛出 DeliveryError
# ---------------------------------------------------------------------------


@patch("src.services.message_dispatcher.get_sender_service")
def test_dispatch_delivery_failure_raises(mock_get_svc, dispatcher, mock_db):
    """sender 返回失败时抛出 DeliveryError"""
    send_result = MagicMock()
    send_result.success = False
    send_result.error_message = "rate limited"

    mock_sender_svc = MagicMock()
    mock_sender_svc.send_text.return_value = send_result
    mock_get_svc.return_value = mock_sender_svc

    request = _make_request(enable_idempotency=False)
    with pytest.raises(DeliveryError):
        dispatcher.dispatch(request)


# ---------------------------------------------------------------------------
# 6. 幂等去重
# ---------------------------------------------------------------------------


def test_idempotency_duplicate_returns_early(dispatcher, mock_db):
    """幂等检查命中时直接返回 duplicate 结果，不投递"""
    # 模拟 DB 查询返回已存在记录
    mock_db.query.return_value.filter.return_value.delete.return_value = 0
    mock_db.query.return_value.filter.return_value.first.return_value = MagicMock()

    request = _make_request(enable_idempotency=True)
    result = dispatcher._check_idempotency(request)

    assert result is not None
    assert result.success is True
    assert result.is_idempotent_duplicate is True


def test_idempotency_no_duplicate_returns_none(dispatcher, mock_db):
    """幂等检查未命中时返回 None，继续正常流程"""
    mock_db.query.return_value.filter.return_value.delete.return_value = 0
    mock_db.query.return_value.filter.return_value.first.return_value = None

    request = _make_request(enable_idempotency=True)
    result = dispatcher._check_idempotency(request)

    assert result is None
    mock_db.add.assert_called_once()


# ---------------------------------------------------------------------------
# 7. _sanitize_content
# ---------------------------------------------------------------------------


def test_sanitize_content_card_json_parsed(dispatcher):
    """card 类型的 JSON 字符串被解析为 dict"""
    raw = json.dumps({"title": "T", "content": "C"})
    result = dispatcher._sanitize_content("card", raw)
    assert isinstance(result, dict)
    assert result["title"] == "T"


def test_sanitize_content_text_calls_sanitize(dispatcher, mock_security):
    """text 类型调用 SecurityManager.sanitize_input"""
    dispatcher._sanitize_content("text", "<script>alert(1)</script>")
    mock_security.sanitize_input.assert_called_once()


def test_sanitize_content_dict_passthrough(dispatcher, mock_security):
    """dict 内容直接透传，不调用 sanitize"""
    data = {"key": "value"}
    result = dispatcher._sanitize_content("text", data)
    assert result is data
    mock_security.sanitize_input.assert_not_called()


# ---------------------------------------------------------------------------
# 8. _parse_card_content 静态方法
# ---------------------------------------------------------------------------


def test_parse_card_content_from_dict():
    """dict 输入提取 title 和 content"""
    content, title = MessageDispatcher._parse_card_content(
        {"title": "Hello", "content": "World"}
    )
    assert content == "World"
    assert title == "Hello"


def test_parse_card_content_from_json_string():
    """JSON 字符串输入先解析再提取"""
    raw = json.dumps({"title": "T", "content": "C"})
    content, title = MessageDispatcher._parse_card_content(raw)
    assert content == "C"
    assert title == "T"


def test_parse_card_content_plain_text():
    """纯文本字符串直接返回，title 为 None"""
    content, title = MessageDispatcher._parse_card_content("plain text")
    assert content == "plain text"
    assert title is None


# ---------------------------------------------------------------------------
# 9. 文件类消息缺少 file_path
# ---------------------------------------------------------------------------


@patch("src.services.message_dispatcher.get_sender_service")
def test_dispatch_file_type_without_path_raises(mock_get_svc, dispatcher):
    """image 类型缺少 file_path 时抛出 InvalidMessageTypeError"""
    mock_get_svc.return_value = MagicMock()

    request = _make_request(
        message_type="image",
        file_path=None,
        enable_idempotency=False,
    )
    with pytest.raises(InvalidMessageTypeError):
        dispatcher.dispatch(request)


# ---------------------------------------------------------------------------
# 10. _handle_result — send_result 为 None
# ---------------------------------------------------------------------------


def test_handle_result_none_send_result_raises(dispatcher, mock_db):
    """send_result 为 None 时抛出 DeliveryError"""
    record = MagicMock()
    request = _make_request()

    with pytest.raises(DeliveryError, match="Feishu API Delivery Failed"):
        dispatcher._handle_result(record, None, request)

    record.mark_as_failed.assert_called_once()
    mock_db.commit.assert_called()


# ---------------------------------------------------------------------------
# 11. _log_audit 异常不阻断主流程
# ---------------------------------------------------------------------------


def test_log_audit_exception_swallowed(dispatcher, mock_registry):
    """审计日志写入失败不应抛出异常"""
    mock_registry._log_audit_event.side_effect = RuntimeError("db error")

    request = _make_request()
    result = DispatchResult(success=True, message_id="m1")

    # 不应抛出
    dispatcher._log_audit(request, "content", result)


# ---------------------------------------------------------------------------
# 12. DispatchRequest 不可变性
# ---------------------------------------------------------------------------


def test_dispatch_request_is_frozen():
    """DispatchRequest 是 frozen dataclass，不可修改"""
    req = _make_request()
    with pytest.raises(AttributeError):
        req.bot_id = "other"
