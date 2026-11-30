import json
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts.transcript_stream_tailer import (
    TranscriptStreamTailer,
    is_network_error,
)


@pytest.fixture
def fake_gemini_home(tmp_path):
    gemini_home = tmp_path / ".gemini"
    return gemini_home


@pytest.fixture
def tailer(fake_gemini_home, tmp_path):
    turns_file = tmp_path / "active_turns.json"
    t = TranscriptStreamTailer(gemini_home=fake_gemini_home, turns_file=turns_file)
    t.sender_service = MagicMock()
    t._sender_initialized = True
    return t


def create_fake_transcript(gemini_home: Path, conv_id: str, lines: list):
    log_dir = (
        gemini_home / "antigravity" / "brain" / conv_id / ".system_generated" / "logs"
    )
    log_dir.mkdir(parents=True, exist_ok=True)
    fpath = log_dir / "transcript.jsonl"
    with open(fpath, "w", encoding="utf-8") as f:
        for item in lines:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return fpath


def append_to_transcript(gemini_home: Path, conv_id: str, lines: list):
    fpath = (
        gemini_home
        / "antigravity"
        / "brain"
        / conv_id
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    with open(fpath, "a", encoding="utf-8") as f:
        for item in lines:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def test_track_new_turn_sets_offset(tailer, fake_gemini_home):
    conv_id = "test-conv-1"
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 1,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hi",
            }
        ],
    )
    turn = tailer.track(conv_id, bot_id="ops", chat_id="chat-1", parent_id="msg-1")
    assert turn.start_offset > 0
    assert turn.last_offset == turn.start_offset
    assert conv_id in tailer.active_turns


def test_poll_detects_reply_and_untracks(tailer, fake_gemini_home, monkeypatch):
    conv_id = "test-conv-2"
    monkeypatch.setattr(tailer, "_record_sent_message", MagicMock())
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 1,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hello",
            }
        ],
    )
    tailer.track(conv_id, bot_id="ops", chat_id="chat-1", parent_id="msg-1")

    # 追加中间工具调用
    append_to_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command"}],
            }
        ],
    )
    events = tailer.poll()
    assert len(events) == 0
    assert conv_id in tailer.active_turns

    # 追加最终文本回复
    append_to_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [],
                "content": "你好，这是测试回复",
            }
        ],
    )
    events = tailer.poll()
    assert len(events) == 1
    assert events[0]["type"] == "reply"
    assert events[0]["content"] == "你好，这是测试回复"
    assert conv_id not in tailer.active_turns
    tailer.sender_service.send_card.assert_called_once()


def test_is_network_error():
    # 常规可自愈中断与内部错误 -> False (不推送飞书)
    assert not is_network_error(
        "The stream was interrupted. Please continue the task you were working on."
    )
    assert not is_network_error(
        "model output error: model output must contain either output text or tool calls"
    )
    assert not is_network_error("Unknown error")
    assert not is_network_error("")
    assert not is_network_error(None)

    # 明确网络故障 -> True (需推送飞书告警)
    assert is_network_error("Network error: failed to fetch")
    assert is_network_error("fetch failed: getaddrinfo ENOTFOUND api.anthropic.com")
    assert is_network_error("Connection refused: 127.0.0.1:443")
    assert is_network_error("ECONNRESET: connection reset by peer")
    assert is_network_error("ETIMEDOUT: connect timeout")
    assert is_network_error("socket hang up")
    assert is_network_error("网络连接异常，无法连接到远程服务器")
    assert is_network_error("当前网络不可用，域名解析失败")


def test_poll_detects_error_silent_for_regular_interrupt(
    tailer, fake_gemini_home, monkeypatch
):
    """验证常规流中断只静默触发自愈重试，不向飞书推送告警卡片"""
    conv_id = "test-conv-regular-err"
    monkeypatch.setattr(tailer, "_record_sent_message", MagicMock())
    monkeypatch.setattr(tailer, "_trigger_auto_retry", MagicMock())
    create_fake_transcript(fake_gemini_home, conv_id, [])
    tailer.track(conv_id, bot_id="ops", chat_id="chat-1", parent_id="msg-1")

    # 追加常规流中断
    append_to_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 1,
                "source": "SYSTEM",
                "type": "ERROR_MESSAGE",
                "content": "Error: The stream was interrupted.",
            }
        ],
    )
    events = tailer.poll()
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "stream was interrupted" in events[0]["error"]
    assert not events[0]["is_network_error"]
    # 核心保障：未调用 send_card！
    tailer.sender_service.send_card.assert_not_called()
    # 核心保障：依然触发了自愈重试！
    tailer._trigger_auto_retry.assert_called_once_with(conv_id)


def test_poll_detects_network_error_pushes_alert(tailer, fake_gemini_home, monkeypatch):
    """验证明确的网络错误依然会向飞书推送红色告警卡片"""
    conv_id = "test-conv-net-err"
    monkeypatch.setattr(tailer, "_record_sent_message", MagicMock())
    monkeypatch.setattr(tailer, "_trigger_auto_retry", MagicMock())
    create_fake_transcript(fake_gemini_home, conv_id, [])
    tailer.track(conv_id, bot_id="ops", chat_id="chat-1", parent_id="msg-1")

    # 追加明确网络错误
    append_to_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 1,
                "source": "SYSTEM",
                "type": "ERROR_MESSAGE",
                "content": "Network error: Connection refused",
            }
        ],
    )
    events = tailer.poll()
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert events[0]["is_network_error"]
    # 网络错误必须向飞书发卡
    tailer.sender_service.send_card.assert_called_once()
    assert tailer.sender_service.send_card.call_args[1]["status"] == "red"
    tailer._trigger_auto_retry.assert_called_once_with(conv_id)


def test_poll_progress_reminder_keeps_tracking(tailer, fake_gemini_home):
    conv_id = "test-conv-progress"
    create_fake_transcript(fake_gemini_home, conv_id, [])
    turn = tailer.track(
        conv_id,
        bot_id="ops",
        chat_id="chat-1",
        timeout_seconds=0.01,
        max_timeout_seconds=10.0,
    )
    time.sleep(0.02)
    events = tailer.poll()
    assert len(events) == 1
    assert events[0]["type"] == "progress"
    # 核心保障：进度提醒绝不弃保，会话依然在监听中！
    assert conv_id in tailer.active_turns
    tailer.sender_service.send_card.assert_called_once()
    assert tailer.sender_service.send_card.call_args[1]["status"] == "orange"


def test_poll_max_timeout_handling(tailer, fake_gemini_home):
    conv_id = "test-conv-max-timeout"
    create_fake_transcript(fake_gemini_home, conv_id, [])
    turn = tailer.track(
        conv_id,
        bot_id="ops",
        chat_id="chat-1",
        timeout_seconds=0.01,
        max_timeout_seconds=0.02,
    )
    time.sleep(0.03)
    events = tailer.poll()
    assert len(events) == 1
    assert events[0]["type"] == "max_timeout"
    # 超过最大容忍时限后才安全卸载
    assert conv_id not in tailer.active_turns


def test_active_turns_persistence(fake_gemini_home, tmp_path):
    turns_file = tmp_path / "active_turns_persist.json"
    t1 = TranscriptStreamTailer(gemini_home=fake_gemini_home, turns_file=turns_file)
    t1.track("conv-persist-1", bot_id="ops", chat_id="chat-1", parent_id="msg-1")
    assert turns_file.exists()

    # 模拟 Daemon 重启，新建实例应能自动从磁盘恢复
    t2 = TranscriptStreamTailer(gemini_home=fake_gemini_home, turns_file=turns_file)
    assert "conv-persist-1" in t2.active_turns
    assert t2.active_turns["conv-persist-1"].bot_id == "ops"


def test_scan_global_brain_silent_for_regular_interrupt(
    tailer, fake_gemini_home, monkeypatch
):
    """验证全局扫描中常规流中断只静默自愈，不推送飞书卡片"""
    conv_id = "conv-global-err-regular"
    monkeypatch.setattr(tailer, "_trigger_auto_retry", MagicMock())
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "hi"},
            {
                "step_index": 2,
                "source": "SYSTEM",
                "type": "ERROR_MESSAGE",
                "content": "The stream was interrupted",
            },
        ],
    )

    events = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events) == 1
    assert events[0]["type"] == "global_error"
    assert events[0]["conv_id"] == conv_id
    assert "stream was interrupted" in events[0]["error"]
    assert not events[0]["is_network_error"]
    # 核心保障：未发卡
    tailer.sender_service.send_card.assert_not_called()
    # 核心保障：已触发自愈
    tailer._trigger_auto_retry.assert_called_once_with(conv_id)


def test_scan_global_brain_detects_network_error_pushes_alert(
    tailer, fake_gemini_home, monkeypatch
):
    """验证全局扫描中明确网络故障会向飞书推送告警卡片"""
    conv_id = "conv-global-err-net"
    monkeypatch.setattr(tailer, "_trigger_auto_retry", MagicMock())
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "hi"},
            {
                "step_index": 2,
                "source": "SYSTEM",
                "type": "ERROR_MESSAGE",
                "content": "getaddrinfo ENOTFOUND api.anthropic.com",
            },
        ],
    )

    events = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events) == 1
    assert events[0]["type"] == "global_error"
    assert events[0]["conv_id"] == conv_id
    assert events[0]["is_network_error"]
    # 核心保障：网络错误发卡
    tailer.sender_service.send_card.assert_called_once()
    assert tailer.sender_service.send_card.call_args[1]["status"] == "red"
    tailer._trigger_auto_retry.assert_called_once_with(conv_id)


def test_scan_global_brain_dedup(tailer, fake_gemini_home, monkeypatch):
    conv_id = "conv-global-err-dedup"
    monkeypatch.setattr(tailer, "_trigger_auto_retry", MagicMock())
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 5,
                "source": "SYSTEM",
                "type": "ERROR_MESSAGE",
                "content": "The stream was interrupted",
            }
        ],
    )

    events1 = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events1) == 1

    # 第二次扫描相同错误，不应重复告警
    events2 = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events2) == 0


def test_scan_global_brain_orphan_reply(tailer, fake_gemini_home, monkeypatch):
    conv_id = "conv-orphan-reply"
    # 该会话未在 active_turns 中被跟踪
    assert conv_id not in tailer.active_turns
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 10,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [],
                "content": "这是孤儿回复补偿",
            }
        ],
    )

    events = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events) == 1
    assert events[0]["type"] == "orphan_reply"
    assert events[0]["content"] == "这是孤儿回复补偿"
    tailer.sender_service.send_card.assert_called_once()


def test_format_card_title(tailer, monkeypatch):
    monkeypatch.setattr(tailer, "_get_alias_for_conv", lambda cid: "gateway")
    monkeypatch.setattr(
        tailer, "_get_conversation_title", lambda cid: "Test Conversation"
    )
    title = tailer._format_card_title("test-conv-id", prefix="💬")
    assert title == "💬 [Astra Gateway] Test Conversation"

    title_err = tailer._format_card_title(
        "test-conv-id", prefix="⚠️", suffix="- 运行异常"
    )
    assert title_err == "⚠️ [Astra Gateway] Test Conversation - 运行异常"


def test_resolve_chat_id_for_bot_fallback(tailer):
    chat_id = tailer._resolve_chat_id_for_bot("ops")
    assert chat_id is not None
    assert chat_id.startswith("oc_")


def test_resolve_bot_context_for_conv(tailer):
    ctx = tailer._resolve_bot_context_for_conv("any-conv")
    assert ctx["bot_id"] is not None
    assert ctx["chat_id"] is not None
    assert ctx["chat_id"].startswith("oc_")


def test_scan_global_brain_does_not_dig_old_replies(tailer, fake_gemini_home):
    """验证：当最新的 PLANNER_RESPONSE 已见时，绝对不会往历史继续倒溯触发旧回复"""
    conv_id = "conv-seen-latest-reply"
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [],
                "content": "这是很久以前的古老问候语",
            },
            {
                "step_index": 8,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [],
                "content": "这是最新的回复",
            },
        ],
    )
    # 模拟最新回复已被记录消费
    tailer._seen_global_replies.add(f"{conv_id}:8")

    events = tailer.scan_global_brain(max_age_seconds=60)
    # 绝不能翻出 step 2 作为孤儿回复！
    assert len(events) == 0
    tailer.sender_service.send_card.assert_not_called()


def test_scan_global_brain_cooldown(tailer, fake_gemini_home):
    """验证：会话刚完成正常轮次的 120 秒冷却期内，孤儿补偿器静默"""
    conv_id = "conv-cooldown-test"
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 5,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [],
                "content": "刚刚完成的回复",
            },
        ],
    )
    # 标记刚在 10 秒前完结
    tailer._last_completed_turn_time[conv_id] = time.time() - 10.0

    events = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events) == 0
    tailer.sender_service.send_card.assert_not_called()


def test_scan_global_brain_skips_healing_content(tailer, fake_gemini_home):
    """验证：系统内部自愈/连接中断恢复消息绝不会作为孤儿用户卡片推送"""
    conv_id = "conv-healing-test"
    create_fake_transcript(
        fake_gemini_home,
        conv_id,
        [
            {
                "step_index": 6,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [],
                "content": "系统此前检测到模型网络长连接断开，已通过底层自愈机制平滑恢复。",
            },
        ],
    )

    events = tailer.scan_global_brain(max_age_seconds=60)
    assert len(events) == 0
    tailer.sender_service.send_card.assert_not_called()
