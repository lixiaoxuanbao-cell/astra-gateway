"""
RPA 路由字段防御测试（2026-08-24 故障修复）

场景回放：合并器曾丢弃 bot_id/chat_type →
  ① chat_type 缺失被静默跳过 → 回复无法路由回飞书
  ② bot_id 缺失 → GatewaySession 查不到 → 误开新终端窗口

修复后行为：两处守卫阻断注入、显式记录失败（走重试链路），
绝不静默继续、绝不因字段缺失开新终端。
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.processors.base_rpa import BaseRPABridge


class DefenseTestBridge(BaseRPABridge):
    """绕开 DB/路由器初始化的最小可测子类"""

    def __init__(self):  # noqa: D107 — 故意不调 super().__init__
        self.name = "test_bridge"
        self.project_root = Path("/tmp")
        self._processing_messages = set()

    def find_target_window(self, session=None) -> dict:  # pragma: no cover
        return {"found": False}

    def inject_text(self, text: str) -> tuple:  # pragma: no cover
        return False, "not expected to be called directly"


def _full_message(**overrides) -> dict:
    base = {
        "message_id": "om_defense_001",
        "chat_id": "oc_test",
        "bot_id": "astra",
        "chat_type": "p2p",
        "sender_id": "ou_test",
        "session_id": "gw_sess_test",
        "type": "text",
        "text": "测试消息",
        "requires_tool_mode": False,
        "timestamp": None,
        "has_attachments": False,
        "attachments": [],
    }
    return {**base, **overrides}


def _make_bridge() -> DefenseTestBridge:
    bridge = DefenseTestBridge()
    bridge.record_processing_failure = MagicMock(return_value=True)
    bridge.mark_as_processed = MagicMock(return_value=True)
    bridge._inject_with_retry = MagicMock(return_value=(True, "injected"))
    return bridge


class TestChatTypeDefense:
    def test_missing_chat_type_blocks_injection(self):
        bridge = _make_bridge()
        msg = _full_message(chat_type=None)

        result = bridge.process_message(msg)

        assert result is False
        bridge.record_processing_failure.assert_called_once()
        reason = bridge.record_processing_failure.call_args[0][1]
        assert "chat_type 缺失" in reason
        # 关键：不得继续注入
        bridge._inject_with_retry.assert_not_called()

    def test_empty_chat_type_also_blocks(self):
        bridge = _make_bridge()
        msg = _full_message(chat_type="")

        assert bridge.process_message(msg) is False
        bridge._inject_with_retry.assert_not_called()


class TestBotIdDefense:
    def test_missing_bot_id_blocks_and_no_new_terminal(self):
        bridge = _make_bridge()
        msg = _full_message(bot_id=None)

        result = bridge.process_message(msg)

        assert result is False
        bridge.record_processing_failure.assert_called_once()
        reason = bridge.record_processing_failure.call_args[0][1]
        assert "bot_id/chat_id 缺失" in reason
        # 关键：不得进入注入链路（曾因此误开新终端）
        bridge._inject_with_retry.assert_not_called()

    def test_missing_chat_id_blocks(self):
        bridge = _make_bridge()
        msg = _full_message(chat_id="")

        assert bridge.process_message(msg) is False
        bridge._inject_with_retry.assert_not_called()


class TestCompleteMessagePasses:
    def test_full_fields_message_injects_normally(self):
        bridge = _make_bridge()
        msg = _full_message()

        result = bridge.process_message(msg)

        assert result is True
        bridge._inject_with_retry.assert_called_once()
        # 注入文本必须携带路由上下文块（回复链路依赖）
        injected_text = bridge._inject_with_retry.call_args[0][0]
        assert "【消息路由上下文" in injected_text
        assert "chat_id: oc_test" in injected_text

    def test_merged_message_failure_records_all_ids(self):
        bridge = _make_bridge()
        msg = _full_message(
            bot_id=None,
            merged_message_ids=["om_a", "om_b"],
        )

        assert bridge.process_message(msg) is False
        recorded_ids = [
            call.args[0] for call in bridge.record_processing_failure.call_args_list
        ]
        assert recorded_ids == ["om_a", "om_b"]


class TestTimeoutAlert:
    """超时消息必须先告警再丢弃（不静默丢失）"""

    def _timeout_msg(self):
        msg = MagicMock()
        msg.message_id = "om_timeout_001"
        msg.bot_id = "astra"
        msg.chat_id = "oc_test"
        msg.created_at = "2026-08-24 03:27:00"
        msg.content = {"text": "是不是不能处理图片和回复类消息？"}
        return msg

    def test_timeout_sends_alert_card_with_target(self, monkeypatch):
        monkeypatch.setenv("RPA_ALERT_API_KEY", "test_key")
        monkeypatch.setenv("RPA_ALERT_API_SECRET", "test_secret")
        bridge = DefenseTestBridge()

        with (
            patch("urllib.request.urlopen") as mock_urlopen,
            patch(
                "src.services.sender_service.get_sender_service",
                side_effect=RuntimeError("sender unavailable"),
            ),
            patch.object(
                bridge,
                "diagnose_system_status",
                return_value={
                    "db_status": "healthy",
                    "window_status": "found",
                    "input_status": "ready",
                },
            ),
        ):
            mock_resp = MagicMock()
            mock_resp.read.return_value = b'{"message": "Message sent successfully"}'
            mock_urlopen.return_value.__enter__.return_value = mock_resp
            bridge._notify_timeout(self._timeout_msg())

        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args[0][0]
        body = json.loads(req.data.decode("utf-8"))
        assert body["bot_id"] == "astra"
        assert body["chat_id"] == "oc_test"
        assert body["content"]["title"] == "⚠️ 消息超时与系统自检报告"
        assert "om_timeout_001" in body["content"]["content"]
        assert "healthy" in body["content"]["content"]
        assert "found" in body["content"]["content"]
        assert "ready" in body["content"]["content"]

    def test_timeout_without_credentials_degrades_to_log(self, monkeypatch):
        monkeypatch.delenv("RPA_ALERT_API_KEY", raising=False)
        monkeypatch.delenv("RPA_ALERT_API_SECRET", raising=False)
        bridge = DefenseTestBridge()

        with (
            patch("urllib.request.urlopen") as mock_urlopen,
            patch(
                "src.services.sender_service.get_sender_service",
                side_effect=RuntimeError("sender unavailable"),
            ),
            patch.object(
                bridge,
                "diagnose_system_status",
                return_value={
                    "db_status": "healthy",
                    "window_status": "found",
                    "input_status": "ready",
                },
            ),
        ):
            bridge._notify_timeout(self._timeout_msg())  # 不应抛异常

        mock_urlopen.assert_not_called()
