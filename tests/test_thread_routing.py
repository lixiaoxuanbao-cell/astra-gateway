import json
from unittest.mock import MagicMock

import pytest

from scripts.antigravity_daemon import (
    handle_system_command,
    resolve_alias_or_conv_id,
    resolve_target_conversation,
)


@pytest.fixture
def mock_data_dir(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    thread_map_file = data_dir / "thread_conversation_map.json"
    bot_map_file = data_dir / "bot_conversation_map.json"
    aliases_file = data_dir / "conversation_aliases.json"
    active_conv_file = data_dir / "active_conversation.txt"

    aliases_file.write_text(
        json.dumps(
            {
                "pradvisor": "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a",
                "ops": "1c94cc94-f18b-44d6-96f5-5a27a5f9e2ce",
                "invest": "3eac5a2b-130b-496d-a355-67eddcc9db25",
            }
        ),
        encoding="utf-8",
    )

    bot_map_file.write_text(
        json.dumps(
            {
                "ops": "1c94cc94-f18b-44d6-96f5-5a27a5f9e2ce",
                "invest_bot": "3eac5a2b-130b-496d-a355-67eddcc9db25",
            }
        ),
        encoding="utf-8",
    )

    active_conv_file.write_text("fallback-active-conv", encoding="utf-8")

    import scripts.antigravity_daemon as daemon

    monkeypatch.setattr(daemon, "DATA_DIR", data_dir)
    monkeypatch.setattr(daemon, "THREAD_MAP_FILE", thread_map_file)
    monkeypatch.setattr(daemon, "BOT_MAP_FILE", bot_map_file)
    monkeypatch.setattr(daemon, "ALIASES_FILE", aliases_file)
    monkeypatch.setattr(daemon, "ACTIVE_CONV_FILE", active_conv_file)

    return {
        "dir": data_dir,
        "thread_map": thread_map_file,
        "bot_map": bot_map_file,
        "aliases": aliases_file,
        "active_conv": active_conv_file,
    }


def test_resolve_alias_or_conv_id(mock_data_dir):
    cid, name = resolve_alias_or_conv_id("pradvisor")
    assert cid == "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a"
    assert name == "pradvisor"

    # 大小写不敏感
    cid2, name2 = resolve_alias_or_conv_id("PRAdvisor")
    assert cid2 == "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a"

    # UUID 直接解析
    uuid_str = "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a"
    cid3, name3 = resolve_alias_or_conv_id(uuid_str)
    assert cid3 == uuid_str
    assert name3 == "pradvisor"

    # 未知别名
    cid4, name4 = resolve_alias_or_conv_id("nonexistent_alias")
    assert cid4 is None
    assert name4 is None


def test_resolve_target_conversation_p0_thread_binding(mock_data_dir):
    # 模拟在 thread_map 中显式绑定话题 thread-123 到 pradvisor
    mock_data_dir["thread_map"].write_text(
        json.dumps(
            {
                "thread-123": {
                    "conversation_id": "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a",
                    "alias": "pradvisor",
                }
            }
        ),
        encoding="utf-8",
    )

    mock_conn = MagicMock()
    # 即使 bot_id 是 ops (默认映射 1c94cc...)，但消息处于 thread-123 中，必须优先路由至 pradvisor
    msg = {
        "bot_id": "ops",
        "raw_content": json.dumps({"root_id": "thread-123"}),
    }
    conv_id, reason = resolve_target_conversation(mock_conn, msg)
    assert conv_id == "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a"
    assert "Thread显式绑定" in reason


def test_resolve_target_conversation_p1_thread_bloodline(mock_data_dir):
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    # 模拟 DB 中历史发出消息反查到 invest 会话
    mock_cur.fetchone.return_value = (
        {"conversation_id": "3eac5a2b-130b-496d-a355-67eddcc9db25"},
        "antigravity",
    )

    msg = {
        "bot_id": "ops",
        "raw_content": json.dumps({"root_id": "parent-msg-999"}),
    }
    conv_id, reason = resolve_target_conversation(mock_conn, msg)
    assert conv_id == "3eac5a2b-130b-496d-a355-67eddcc9db25"
    assert "Thread话题血缘匹配" in reason


def test_resolve_target_conversation_p2_bot_mapping(mock_data_dir):
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.return_value = None  # DB 未查到

    msg = {
        "bot_id": "invest_bot",
        "raw_content": "{}",
    }
    conv_id, reason = resolve_target_conversation(mock_conn, msg)
    assert conv_id == "3eac5a2b-130b-496d-a355-67eddcc9db25"
    assert "Bot专属映射" in reason


def test_resolve_target_conversation_p3_active_conv_fallback(mock_data_dir):
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.return_value = None

    msg = {
        "bot_id": "unknown_bot",
        "raw_content": "{}",
    }
    conv_id, reason = resolve_target_conversation(mock_conn, msg)
    assert conv_id == "fallback-active-conv"
    assert "当前活跃会话兜底" in reason


def test_handle_system_command_bind(mock_data_dir, monkeypatch):
    mock_sender = MagicMock()
    mock_sender.send_card.return_value = MagicMock(message_id="sent-card-1")
    monkeypatch.setattr(
        "scripts.antigravity_daemon.get_sender_service", lambda: mock_sender
    )

    mock_conn = MagicMock()
    msg = {
        "message_id": "om_111222333",
        "chat_id": "oc_test_chat",
        "bot_id": "ops",
        "raw_content": json.dumps({"root_id": "om_root_999"}),
    }

    # 执行 /bind pradvisor
    handled = handle_system_command(mock_conn, msg, "/bind pradvisor")
    assert handled is True

    # 验证保存到 thread_conversation_map.json
    saved_map = json.loads(mock_data_dir["thread_map"].read_text(encoding="utf-8"))
    assert "om_root_999" in saved_map
    assert (
        saved_map["om_root_999"]["conversation_id"]
        == "88bf69c2-c41a-4aab-b488-c8dd7f6f8c7a"
    )
    assert saved_map["om_root_999"]["alias"] == "pradvisor"

    # 验证发送确认卡片
    mock_sender.send_card.assert_called_once()
    assert mock_sender.send_card.call_args[1]["status"] == "green"


def test_handle_system_command_unbind(mock_data_dir, monkeypatch):
    mock_sender = MagicMock()
    monkeypatch.setattr(
        "scripts.antigravity_daemon.get_sender_service", lambda: mock_sender
    )

    # 预设绑定
    mock_data_dir["thread_map"].write_text(
        json.dumps({"om_root_999": {"conversation_id": "conv-1", "alias": "test"}}),
        encoding="utf-8",
    )

    mock_conn = MagicMock()
    msg = {
        "message_id": "om_unbind_1",
        "chat_id": "oc_test_chat",
        "bot_id": "ops",
        "raw_content": json.dumps({"root_id": "om_root_999"}),
    }

    handled = handle_system_command(mock_conn, msg, "/unbind")
    assert handled is True

    saved_map = json.loads(mock_data_dir["thread_map"].read_text(encoding="utf-8"))
    assert "om_root_999" not in saved_map
    mock_sender.send_card.assert_called_once()


def test_handle_system_command_non_command(mock_data_dir):
    mock_conn = MagicMock()
    msg = {"message_id": "om_normal_1", "raw_content": "{}"}
    handled = handle_system_command(mock_conn, msg, "这是一条普通的聊天指令")
    assert handled is False
