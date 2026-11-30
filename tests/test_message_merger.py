"""
契约测试：RPA 消息合并器不得丢弃路由字段

背景（2026-08-24 故障）：图片+文字 10 秒内连发触发合并，
_merge_group 白名单重建 dict 丢掉 bot_id/chat_type 等字段，
导致 ① 开新终端 ② 回复无法路由回飞书（silent_skip_no_target）。

RoutedMessage（src/models/routing.py）为字段唯一来源，
本测试逐一断言合并后字段存活，防止回归。
"""

from datetime import datetime, timedelta

from src.models.routing import MERGED_CONTENT_FIELDS, RoutedMessage
from src.processors.message_merger import merge_messages_by_window

# 路由字段 = 全部字段 - 内容字段（内容字段有自己的合并语义）
ROUTING_FIELDS = RoutedMessage.field_names() - MERGED_CONTENT_FIELDS


def _make_message(index: int, **overrides) -> dict:
    """构造一条字段齐全的出队消息（形态同 base_rpa.py DB 出队）"""
    base = {
        "message_id": f"om_test_{index:03d}",
        "chat_id": "oc_test_chat",
        "bot_id": "astra",
        "chat_type": "p2p",
        "sender_id": "ou_test_sender",
        "session_id": "gw_sess_test",
        "parent_id": "",
        "type": "text",
        "text": f"消息{index}",
        "requires_tool_mode": False,
        "timestamp": datetime.now() - timedelta(seconds=60 - index),
        "has_attachments": False,
        "attachments": [],
    }
    return {**base, **overrides}


class TestMergePreservesRoutingFields:
    """合并必须保留全部路由字段（取组内最新一条的值）"""

    def test_merge_preserves_all_routing_fields(self):
        msgs = [
            _make_message(1),
            _make_message(2, session_id="gw_sess_latest"),
        ]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        assert len(merged) == 1
        for field in ROUTING_FIELDS:
            assert merged[0][field] == msgs[-1][field], (
                f"合并丢弃了路由字段 {field}: "
                f"expected={msgs[-1][field]!r}, got={merged[0].get(field, '<缺失>')!r}"
            )

    def test_merge_contract_every_routed_message_field_survives(self):
        """结果 dict 必须覆盖 RoutedMessage 声明的每一个字段"""
        msgs = [_make_message(1), _make_message(2)]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        missing = RoutedMessage.field_names() - set(merged[0].keys())
        assert not missing, f"合并结果缺少字段: {sorted(missing)}"

    def test_merged_from_message_dict_roundtrip(self):
        """合并结果可无损转为 RoutedMessage（schema 收口验证）"""
        msgs = [_make_message(1), _make_message(2)]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        routed = RoutedMessage.from_message_dict(merged[0])
        assert routed.bot_id == "astra"
        assert routed.chat_type == "p2p"
        assert routed.chat_id == "oc_test_chat"


class TestMergeContentSemantics:
    """内容字段合并语义保持不变（回归保护）"""

    def test_text_joined_in_order(self):
        msgs = [_make_message(1, text="第一条"), _make_message(2, text="第二条")]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        assert merged[0]["text"] == "第一条\n第二条"

    def test_attachments_concatenated(self):
        att1 = [{"file_key": "k1", "local_path": "/tmp/a.png"}]
        att2 = [{"file_key": "k2", "local_path": "/tmp/b.png"}]
        msgs = [
            _make_message(1, attachments=att1, has_attachments=True),
            _make_message(2, attachments=att2, has_attachments=True),
        ]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        assert merged[0]["attachments"] == att1 + att2
        assert merged[0]["has_attachments"] is True

    def test_merged_message_ids_collected(self):
        msgs = [_make_message(1), _make_message(2)]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        assert merged[0]["merged_message_ids"] == ["om_test_001", "om_test_002"]
        assert merged[0]["is_merged"] is True

    def test_message_id_takes_latest(self):
        msgs = [_make_message(1), _make_message(2)]
        merged = merge_messages_by_window(msgs, window_seconds=10)

        assert merged[0]["message_id"] == "om_test_002"


class TestSingleMessagePassthrough:
    """单条消息原样透传（不进合并路径）"""

    def test_single_message_returned_as_is(self):
        msg = _make_message(1)
        result = merge_messages_by_window([msg], window_seconds=10)

        assert len(result) == 1
        assert result[0] is msg  # 原字典引用直接透传

    def test_window_not_closed_returns_empty(self):
        msg = _make_message(1, timestamp=datetime.now())
        result = merge_messages_by_window([msg], window_seconds=30)

        assert result == []
