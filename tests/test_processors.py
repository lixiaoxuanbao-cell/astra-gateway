"""测试 processors 模块 — message_merger / path_assembler / base_rpa"""

from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.processors.message_merger import (
    _get_latest_timestamp,
    _group_by_chat_id,
    _is_window_closed,
    _merge_group,
    merge_messages_by_window,
)
from src.processors.path_assembler import (
    _build_attachment_lines,
    assemble_injection_text,
)

# ---------------------------------------------------------------------------
# message_merger
# ---------------------------------------------------------------------------


class TestGroupByChatId:
    """_group_by_chat_id 分组逻辑"""

    def test_group_by_chat_id_single_group(self):
        msgs = [
            {"chat_id": "c1", "text": "a"},
            {"chat_id": "c1", "text": "b"},
        ]
        groups = _group_by_chat_id(msgs)
        assert len(groups) == 1
        assert len(groups["c1"]) == 2

    def test_group_by_chat_id_multiple_groups(self):
        msgs = [
            {"chat_id": "c1", "text": "a"},
            {"chat_id": "c2", "text": "b"},
            {"chat_id": "c1", "text": "c"},
        ]
        groups = _group_by_chat_id(msgs)
        assert set(groups.keys()) == {"c1", "c2"}
        assert len(groups["c1"]) == 2
        assert len(groups["c2"]) == 1

    def test_group_by_chat_id_empty_chat_id(self):
        msgs = [{"text": "no chat_id"}]
        groups = _group_by_chat_id(msgs)
        assert "" in groups


# ---------------------------------------------------------------------------
# _get_latest_timestamp
# ---------------------------------------------------------------------------


class TestGetLatestTimestamp:
    """_get_latest_timestamp 时间戳提取"""

    def test_returns_none_for_empty_list(self):
        assert _get_latest_timestamp([]) is None

    def test_returns_none_when_no_timestamps(self):
        assert _get_latest_timestamp([{"text": "hi"}]) is None

    def test_picks_latest_datetime(self):
        t1 = datetime(2026, 1, 1, 10, 0)
        t2 = datetime(2026, 1, 1, 12, 0)
        msgs = [{"timestamp": t1}, {"timestamp": t2}]
        assert _get_latest_timestamp(msgs) == t2

    def test_parses_iso_string(self):
        msgs = [{"timestamp": "2026-01-01T10:00:00"}]
        result = _get_latest_timestamp(msgs)
        assert result == datetime(2026, 1, 1, 10, 0)

    def test_skips_invalid_string(self):
        msgs = [
            {"timestamp": "not-a-date"},
            {"timestamp": datetime(2026, 3, 1)},
        ]
        assert _get_latest_timestamp(msgs) == datetime(2026, 3, 1)


# ---------------------------------------------------------------------------
# _is_window_closed
# ---------------------------------------------------------------------------


class TestIsWindowClosed:
    """_is_window_closed 窗口关闭判断"""

    def test_window_closed_when_past_deadline(self):
        old = datetime.now() - timedelta(seconds=20)
        msgs = [{"timestamp": old}]
        assert _is_window_closed(msgs, datetime.now(), window_seconds=10) is True

    def test_window_open_when_within_deadline(self):
        recent = datetime.now() - timedelta(seconds=3)
        msgs = [{"timestamp": recent}]
        assert _is_window_closed(msgs, datetime.now(), window_seconds=10) is False

    def test_window_closed_when_no_timestamp(self):
        msgs = [{"text": "no ts"}]
        assert _is_window_closed(msgs, datetime.now(), window_seconds=10) is True


# ---------------------------------------------------------------------------
# _merge_group
# ---------------------------------------------------------------------------


class TestMergeGroup:
    """_merge_group 消息合并"""

    def test_merges_texts_in_order(self):
        t1 = datetime(2026, 1, 1, 10, 0)
        t2 = datetime(2026, 1, 1, 10, 1)
        msgs = [
            {
                "message_id": "m1",
                "chat_id": "c1",
                "text": "hello",
                "timestamp": t1,
                "type": "text",
            },
            {
                "message_id": "m2",
                "chat_id": "c1",
                "text": "world",
                "timestamp": t2,
                "type": "text",
            },
        ]
        merged = _merge_group(msgs)
        assert merged["text"] == "hello\nworld"
        assert merged["message_id"] == "m2"
        assert merged["is_merged"] is True
        assert set(merged["merged_message_ids"]) == {"m1", "m2"}

    def test_merges_attachments(self):
        t1 = datetime(2026, 1, 1, 10, 0)
        msgs = [
            {
                "message_id": "m1",
                "chat_id": "c1",
                "text": "",
                "timestamp": t1,
                "type": "text",
                "attachments": [{"file_key": "f1"}],
                "has_attachments": True,
            },
            {
                "message_id": "m2",
                "chat_id": "c1",
                "text": "",
                "timestamp": t1,
                "type": "text",
                "attachments": [{"file_key": "f2"}],
                "has_attachments": True,
            },
        ]
        merged = _merge_group(msgs)
        assert len(merged["attachments"]) == 2
        assert merged["has_attachments"] is True

    def test_requires_tool_mode_any(self):
        t = datetime(2026, 1, 1)
        msgs = [
            {
                "message_id": "m1",
                "chat_id": "c1",
                "text": "a",
                "timestamp": t,
                "requires_tool_mode": False,
            },
            {
                "message_id": "m2",
                "chat_id": "c1",
                "text": "b",
                "timestamp": t,
                "requires_tool_mode": True,
            },
        ]
        merged = _merge_group(msgs)
        assert merged["requires_tool_mode"] is True


# ---------------------------------------------------------------------------
# merge_messages_by_window (integration of above helpers)
# ---------------------------------------------------------------------------


class TestMergeMessagesByWindow:
    """merge_messages_by_window 端到端合并"""

    def test_empty_input(self):
        assert merge_messages_by_window([]) == []

    def test_single_message_window_closed(self):
        old = datetime.now() - timedelta(seconds=20)
        msgs = [{"chat_id": "c1", "message_id": "m1", "text": "hi", "timestamp": old}]
        result = merge_messages_by_window(msgs, window_seconds=10)
        assert len(result) == 1
        assert result[0]["message_id"] == "m1"

    def test_skips_open_window(self):
        recent = datetime.now() - timedelta(seconds=2)
        msgs = [
            {"chat_id": "c1", "message_id": "m1", "text": "hi", "timestamp": recent}
        ]
        result = merge_messages_by_window(msgs, window_seconds=10)
        assert result == []

    def test_merges_multiple_in_closed_window(self):
        old = datetime.now() - timedelta(seconds=30)
        msgs = [
            {
                "chat_id": "c1",
                "message_id": "m1",
                "text": "a",
                "timestamp": old,
                "type": "text",
            },
            {
                "chat_id": "c1",
                "message_id": "m2",
                "text": "b",
                "timestamp": old + timedelta(seconds=1),
                "type": "text",
            },
        ]
        result = merge_messages_by_window(msgs, window_seconds=10)
        assert len(result) == 1
        assert result[0]["is_merged"] is True


# ---------------------------------------------------------------------------
# path_assembler
# ---------------------------------------------------------------------------


class TestBuildAttachmentLines:
    """_build_attachment_lines 附件行构建"""

    def test_image_attachment(self):
        atts = [{"local_path": "/tmp/img.png", "file_type": "image"}]
        lines = _build_attachment_lines(atts)
        assert len(lines) == 1
        assert "[图片]" in lines[0]
        assert "/tmp/img.png" in lines[0]

    def test_missing_local_path(self):
        atts = [{"file_key": "fk_123", "file_type": "file"}]
        lines = _build_attachment_lines(atts)
        assert "附件下载失败" in lines[0]
        assert "fk_123" in lines[0]

    def test_relative_path_with_project_root(self):
        atts = [{"local_path": "data/file.pdf", "file_type": "file"}]
        root = Path("/project")
        lines = _build_attachment_lines(atts, project_root=root)
        assert "/project/data/file.pdf" in lines[0]

    def test_unknown_file_type_uses_raw_name(self):
        atts = [{"local_path": "/tmp/x.bin", "file_type": "custom_type"}]
        lines = _build_attachment_lines(atts)
        assert "[custom_type]" in lines[0]


class TestAssembleInjectionText:
    """assemble_injection_text 注入文本组装"""

    def test_text_only(self):
        result = assemble_injection_text("hello", [])
        assert result == "hello"

    def test_text_with_attachments(self):
        atts = [{"local_path": "/tmp/a.png", "file_type": "image"}]
        result = assemble_injection_text("look at this", atts)
        assert "look at this" in result
        assert "附件：" in result
        assert "[图片]" in result

    def test_attachments_only_no_text(self):
        atts = [{"local_path": "/tmp/a.png", "file_type": "image"}]
        result = assemble_injection_text("", atts)
        assert result.startswith("附件：")

    def test_with_context_injection(self):
        from src.models.routing import MessageContext

        ctx = MessageContext(
            chat_id="chat_1",
            bot_id="bot_1",
            channel_code=1,
            chat_type="p2p",
            sender_name="Alice",
            parent_id="parent_msg_1",
        )
        result = assemble_injection_text("hi", [], context=ctx)
        assert "hi" in result
        assert "bot_id: bot_1" in result
        assert "chat_id: chat_1" in result
        assert "发送人: Alice" in result
        assert "parent_msg_1" in result

    def test_context_injection_failure_graceful(self):
        """context.to_injection_text() 抛异常时不崩溃"""
        ctx = MagicMock()
        ctx.to_injection_text.side_effect = RuntimeError("boom")
        # sender_name / parent_id 不存在时 getattr 返回 ""
        result = assemble_injection_text("hi", [], context=ctx)
        # 应回退到 body 本身
        assert "hi" in result

    def test_empty_text_empty_attachments(self):
        result = assemble_injection_text("", [])
        assert result == ""


# ---------------------------------------------------------------------------
# base_rpa (mock-heavy, 仅测试可隔离的公共方法)
# ---------------------------------------------------------------------------


class TestBaseRPAMarkAllMessageIds:
    """BaseRPABridge._mark_all_message_ids 标记逻辑"""

    @patch("src.processors.base_rpa.get_db_session")
    @patch("src.processors.base_rpa.MessageBus")
    @patch("src.processors.base_rpa.fcntl")
    def _make_bridge(self, mock_fcntl, mock_bus, mock_db):
        """构造一个最小化的 BaseRPABridge 子类实例"""
        from src.processors.base_rpa import BaseRPABridge

        class _Stub(BaseRPABridge):
            def find_target_window(self, session=None):
                return {"found": False}

            def inject_text(self, text, **kwargs):
                return False, "stub"

        mock_db.return_value.__enter__ = MagicMock()
        mock_db.return_value.__exit__ = MagicMock()

        with patch.object(_Stub, "_acquire_singleton_lock"):
            with patch.object(_Stub, "_resolve_consumer_id", return_value="c1"):
                bridge = _Stub(
                    name="test",
                    poll_interval=1,
                    bot_names=["bot1"],
                    consumer_id="c1",
                )
        return bridge

    def test_mark_merged_ids(self):
        bridge = self._make_bridge()
        bridge.mark_as_processed = MagicMock()
        msg = {"merged_message_ids": ["m1", "m2", "m3"]}
        bridge._mark_all_message_ids(msg)
        assert bridge.mark_as_processed.call_count == 3

    def test_mark_single_id(self):
        bridge = self._make_bridge()
        bridge.mark_as_processed = MagicMock()
        msg = {"message_id": "m1"}
        bridge._mark_all_message_ids(msg)
        bridge.mark_as_processed.assert_called_once_with("m1")
