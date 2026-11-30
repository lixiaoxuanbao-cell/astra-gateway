"""dispatcher 幂等撤销测试（2026-10-05 修复）

修复前：幂等登记发生在投递前且失败不撤销 → 60s 内同参数重发被误判
重复，watcher 类自动重试把"被拦截"误读为发送成功而丢消息。
修复后：记录/投递/回写任一环节抛异常 → 撤销本请求幂等登记后原样上抛。
"""

from unittest.mock import MagicMock, patch

import pytest

from src.services.dispatch_errors import DeliveryError
from src.services.message_dispatcher import (
    DispatchRequest,
    DispatchSource,
    MessageDispatcher,
)

pytestmark = pytest.mark.unit


def _make_dispatcher() -> MessageDispatcher:
    return MessageDispatcher(MagicMock(), MagicMock(), MagicMock())


def _make_request(**overrides) -> DispatchRequest:
    defaults = {
        "bot_id": "astra",
        "message_type": "text",
        "content": "hello",
        "consumer_id": "c_test",
        "source": DispatchSource.MCP,
        "chat_id": "oc_test",
    }
    defaults.update(overrides)
    return DispatchRequest(**defaults)


def _patch_pipeline(**overrides):
    """patch dispatch 全链路步骤；返回 (上下文管理器, 撤销调用记录)

    overrides: deliver / handle / record 三个 Mock 可定制（默认成功）
    """
    deliver = overrides.pop("deliver", MagicMock(return_value=MagicMock(success=True)))
    handle = overrides.pop("handle", MagicMock(return_value=MagicMock(success=True)))
    record = overrides.pop("record", MagicMock(return_value=MagicMock()))
    clear = MagicMock()
    cm = patch.multiple(
        MessageDispatcher,
        _resolve_route=MagicMock(
            side_effect=lambda req: (req, MagicMock(success=True))
        ),
        _sanitize_content=MagicMock(side_effect=lambda t, c: c),
        _validate_content_size=MagicMock(),
        _check_idempotency=MagicMock(return_value=None),
        _record_message=record,
        _deliver=deliver,
        _handle_result=handle,
        _clear_idempotency=clear,
        _log_audit=MagicMock(),
    )
    return cm, clear


# ---------------------------------------------------------------------------
#  失败 → 撤销幂等登记
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_delivery_error_clears_idempotency():
    dp = _make_dispatcher()
    cm, clear = _patch_pipeline(
        deliver=MagicMock(side_effect=DeliveryError("feishu down"))
    )

    with cm, pytest.raises(DeliveryError):
        dp.dispatch(_make_request())

    clear.assert_called_once()


@pytest.mark.unit
def test_handle_result_error_clears_idempotency():
    """_handle_result 抛 DeliveryError（投递返回失败结果）同样撤销"""
    dp = _make_dispatcher()
    cm, clear = _patch_pipeline(
        handle=MagicMock(side_effect=DeliveryError("send failed"))
    )

    with cm, pytest.raises(DeliveryError):
        dp.dispatch(_make_request())

    clear.assert_called_once()


@pytest.mark.unit
def test_record_message_error_clears_idempotency():
    dp = _make_dispatcher()
    cm, clear = _patch_pipeline(record=MagicMock(side_effect=RuntimeError("db down")))

    with cm, pytest.raises(RuntimeError):
        dp.dispatch(_make_request())

    clear.assert_called_once()


@pytest.mark.unit
def test_success_does_not_clear_idempotency():
    dp = _make_dispatcher()
    cm, clear = _patch_pipeline()

    with cm:
        dp.dispatch(_make_request())

    clear.assert_not_called()


@pytest.mark.unit
def test_failure_without_idempotency_flag_skips_clear():
    dp = _make_dispatcher()
    cm, clear = _patch_pipeline(deliver=MagicMock(side_effect=DeliveryError("boom")))

    with cm, pytest.raises(DeliveryError):
        dp.dispatch(_make_request(enable_idempotency=False))

    clear.assert_not_called()


# ---------------------------------------------------------------------------
#  _clear_idempotency：删除 + 提交；失败不掩盖原始异常
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_clear_idempotency_deletes_and_commits():
    dp = _make_dispatcher()

    dp._clear_idempotency(_make_request())

    dp._db.query.return_value.filter.return_value.delete.assert_called_once()
    dp._db.commit.assert_called_once()


@pytest.mark.unit
def test_clear_idempotency_swallows_db_error():
    dp = _make_dispatcher()
    dp._db.commit.side_effect = RuntimeError("db gone")

    # 不得抛出：撤销失败只记日志，不掩盖正在上抛的原始异常
    dp._clear_idempotency(_make_request())
    dp._db.rollback.assert_called_once()


# ---------------------------------------------------------------------------
#  指纹与 duplicate 状态
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_fingerprint_deterministic_and_sensitive():
    r1 = _make_request()
    r2 = _make_request()
    assert MessageDispatcher._idempotency_fingerprint(r1) == (
        MessageDispatcher._idempotency_fingerprint(r2)
    )
    r3 = _make_request(content="different")
    assert MessageDispatcher._idempotency_fingerprint(r1) != (
        MessageDispatcher._idempotency_fingerprint(r3)
    )


@pytest.mark.unit
def test_duplicate_result_status_is_honest():
    """duplicate 返回 status 必须是 duplicate_suppressed，不再冒充 sent"""
    dp = _make_dispatcher()
    # db mock：purge delete 正常，exists first 命中
    dp._db.query.return_value.filter.return_value.first.return_value = ("id",)

    result = dp._check_idempotency(_make_request())

    assert result is not None
    assert result.is_idempotent_duplicate is True
    assert result.status == "duplicate_suppressed"
