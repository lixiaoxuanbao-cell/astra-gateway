import sqlite3
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

from scripts.gemini_daemon import GeminiSessionWatcher, GoogleProxyGuard


@pytest.fixture
def watcher():
    w = GeminiSessionWatcher(dry_run=True)
    # mock proxy guard and feishu sender to avoid external calls
    w.proxy_guard = MagicMock()
    w._sender_service = MagicMock()
    return w


def test_excluded_patterns_ignored(watcher):
    excluded_lines = [
        "20261029-195535.132 [com.apple.root.user-initiated-qos.cooperative] [BardActivityStatusServiceImpl.swift fetchStatus():56] Failed to fetch bard activity preference: domain=com.google.iRPC.Error code=14",
        "20261029-195815.761 [com.apple.main-thread] [ConversationListController.swift reloadConversations(isAgentChat:trigger:): domain=com.google.iRPC.Error code=14",
        "20261029-195816.000 [com.apple.main-thread] [RemoteControlServiceImpl.swift registerDevice(): domain=com.google.iRPC.Error code=14",
        "20261029-195816.100 [com.apple.main-thread] [ClientPresenceServiceImpl.swift sendPresenceRpc(): domain=com.google.iRPC.Error code=14",
        "20261029-195816.200 [com.apple.main-thread] [UserStatusServiceImpl.swift performRefresh(): domain=com.google.iRPC.Error code=14",
    ]

    with patch.object(watcher, "heal_conversation") as mock_heal:
        for line in excluded_lines:
            watcher.process_log_line(line)
        mock_heal.assert_not_called()


def test_non_streaming_component_irpc_ignored(watcher):
    # An iRPC error not in streaming components should not heal conversation
    line = "20261029-195816.300 [com.apple.main-thread] [SomeOtherService.swift foo(): domain=com.google.iRPC.Error code=14"
    with patch.object(watcher, "heal_conversation") as mock_heal:
        watcher.process_log_line(line)
        mock_heal.assert_not_called()
        watcher.proxy_guard.check_and_heal.assert_called_with(force=False)


def test_streaming_component_irpc_triggers_heal(watcher):
    line = "20261029-160445.345 [com.apple.root.user-initiated-qos.cooperative] [ChatQueryHandler.swift processStreamResponses(responseStream:rpc:sessionId:chatMessage:clientToolsEnabled:initialSendIndex:mentionedToolNames:isRegeneration:kind:ownsQueryTelemetry:):1787] [Stream] [120.295s] Loop exited with ERROR after 10 responses: domain=com.google.iRPC.Error code=14"
    with patch.object(watcher, "heal_conversation") as mock_heal:
        watcher.process_log_line(line)
        mock_heal.assert_called_once()
        assert "ChatQueryHandler" in mock_heal.call_args[1]["reason"]


def test_start_new_chat_resets_active_state(watcher):
    watcher.active_chat_uuid = "c_ed9ea370ee27102d"
    watcher.active_robin_id = "c_5318aaec545fb9c8"
    watcher.consecutive_suppressed_refresh = 5

    line = "20261029-195547.726 [com.apple.main-thread] [ChatStoreImpl.swift startNewChat(notebookID:projectID:isPersistent:reuseEmptyChat:text:autoSubmit:):1197] Starting new persistent chat [REDACTED]"
    with patch.object(watcher, "heal_conversation") as mock_heal:
        watcher.process_log_line(line)
        assert watcher.active_chat_uuid is None
        assert watcher.active_robin_id is None
        assert watcher.consecutive_suppressed_refresh == 0
        mock_heal.assert_not_called()


def test_resolve_chat_uuid_no_fallback(watcher):
    # Candidate None or REDACTED must return None, None
    assert watcher.resolve_chat_uuid(None) == (None, None)
    assert watcher.resolve_chat_uuid("") == (None, None)
    assert watcher.resolve_chat_uuid("REDACTED") == (None, None)
    assert watcher.resolve_chat_uuid("invalid_id") == (None, None)


def test_heal_conversation_without_valid_chat_does_not_reload(watcher):
    watcher.active_chat_uuid = None
    watcher.active_robin_id = None

    with patch.object(watcher, "trigger_deeplink_reload") as mock_reload:
        res = watcher.heal_conversation(reason="iRPC Error 14")
        assert res is False
        mock_reload.assert_not_called()
        watcher.proxy_guard.check_and_heal.assert_called_with(force=True)


def test_empty_conversation_protected(watcher, tmp_path):
    # Create a mock sqlite DB with 0 messages for chat c_0000000000000001
    db_path = tmp_path / "ChatInfo2.store"
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.execute(
            "CREATE TABLE ZCHATMESSAGESTOREDMODEL (Z_PK INTEGER PRIMARY KEY, ZCHATUUID TEXT);"
        )
        conn.execute(
            "CREATE TABLE ZCHATINFOSTOREDMODEL (ZCHATUUID TEXT, ZROBINCONVERSATIONID TEXT);"
        )
        conn.execute(
            "INSERT INTO ZCHATINFOSTOREDMODEL VALUES ('c_0000000000000001', 'c_0000000000000001');"
        )
    conn.close()

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        assert watcher.is_empty_or_new_conversation("c_0000000000000001") is True

        with patch.object(watcher, "trigger_deeplink_reload") as mock_reload:
            res = watcher.heal_conversation(target_id="c_0000000000000001")
            assert res is False
            mock_reload.assert_not_called()


def test_trigger_deeplink_reload_validation(watcher):
    with patch("subprocess.run") as mock_sub:
        mock_sub.return_value.returncode = 0
        # Valid UUID
        assert watcher.trigger_deeplink_reload("c_ed9ea370ee27102d") is True
        mock_sub.assert_called_once_with(
            ["open", "-g", "googlegemini://conversation/c_ed9ea370ee27102d"],
            capture_output=True,
            text=True,
            timeout=5,
        )

        mock_sub.reset_mock()
        # Invalid UUIDs
        assert watcher.trigger_deeplink_reload(None) is False
        assert watcher.trigger_deeplink_reload("REDACTED") is False
        assert watcher.trigger_deeplink_reload("invalid") is False
        mock_sub.assert_not_called()


def _create_mock_chat_store(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.execute(
            "CREATE TABLE ZCHATINFOSTOREDMODEL ("
            "Z_PK INTEGER PRIMARY KEY, "
            "ZCHATUUID TEXT, "
            "ZROBINCONVERSATIONID TEXT, "
            "ZLASTUPDATEDTIME REAL"
            ");"
        )
        conn.execute(
            "CREATE TABLE ZCHATMESSAGESTOREDMODEL ("
            "Z_PK INTEGER PRIMARY KEY, "
            "ZCHATUUID TEXT, "
            "ZMESSAGEUUID TEXT, "
            "ZMESSAGEINDEX INTEGER, "
            "ZCREATEDTIME REAL"
            ");"
        )
        # 1) Newest blank chat (0 messages) — must be skipped by backfill
        conn.execute(
            "INSERT INTO ZCHATINFOSTOREDMODEL VALUES (1, 'c_0000000000000099', '', 900.0);"
        )
        # 2) Older non-empty chat
        conn.execute(
            "INSERT INTO ZCHATINFOSTOREDMODEL VALUES (2, 'c_1111111111111111', 'c_1111111111111111', 500.0);"
        )
        conn.execute(
            "INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (1, 'c_1111111111111111', 'm_1', 0, 500.0);"
        )
        # 3) Latest non-empty active chat with distinct robin ID
        conn.execute(
            "INSERT INTO ZCHATINFOSTOREDMODEL VALUES (3, 'c_644357adee6d4a28', 'c_04e4ec7b179cfe74', 800.0);"
        )
        conn.execute(
            "INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (2, 'c_644357adee6d4a28', 'm_2', 0, 790.0);"
        )
        conn.execute(
            "INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (3, 'c_644357adee6d4a28', 'm_3', 1, 795.0);"
        )
    conn.close()


def test_redacted_backfill_skips_empty_and_protects_new_chat_index_zero(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "ChatInfo2.store"
    _create_mock_chat_store(db_path)

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        # 1) First message in a brand-new chat (index 0) must NOT backfill to an older chat
        w_new = GeminiSessionWatcher(dry_run=True)
        w_new.process_log_line(
            "20261104-065900.000 [main] [ChatMessageSender.swift sendChatMessage():725] "
            "Message acknowledged: chat [REDACTED], message [REDACTED], index 0, delivery status: ok"
        )
        assert w_new.active_chat_uuid is None
        assert w_new.active_robin_id is None

        # 2) Opening an existing chat ([REDACTED]) backfills latest non-empty chat (skipping 0-msg chat)
        w_open = GeminiSessionWatcher(dry_run=True)
        w_open.process_log_line(
            "20261104-065902.509 [main] [ChatMessageLoader.swift openChat(_:pollingConversationID:attempt:):288] "
            "Chat connection request sent: [REDACTED]"
        )
        assert w_open.active_chat_uuid == "c_644357adee6d4a28"
        assert w_open.active_robin_id == "c_04e4ec7b179cfe74"

        # 3) Sending message with index > 0 in redacted chat also backfills
        w_ack = GeminiSessionWatcher(dry_run=True)
        w_ack.process_log_line(
            "20261104-065909.748 [main] [ChatMessageSender.swift sendChatMessage():725] "
            "Message acknowledged: chat [REDACTED], message [REDACTED], index 12, delivery status: ok"
        )
        assert w_ack.active_chat_uuid == "c_644357adee6d4a28"
        assert w_ack.active_robin_id == "c_04e4ec7b179cfe74"


def test_punctual_sync_refreshes_stale_active_chat_uuid(watcher, tmp_path):
    db_path = tmp_path / "ChatInfo2.store"
    _create_mock_chat_store(db_path)

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        watcher.active_chat_uuid = "c_1111111111111111"
        watcher.active_robin_id = "c_1111111111111111"

        watcher.process_log_line(
            "20261104-070000.000 [bg] [PunctualClient.swift] objectId=/bard-client-sync/c_04e4ec7b179cfe74"
        )
        assert watcher.active_chat_uuid == "c_644357adee6d4a28"
        assert watcher.active_robin_id == "c_04e4ec7b179cfe74"


def test_quota_exhausted_alerts_without_deeplink_and_suppresses_cascades(tmp_path):
    db_path = tmp_path / "ChatInfo2.store"
    _create_mock_chat_store(db_path)

    live_watcher = GeminiSessionWatcher(dry_run=False)
    live_watcher.ENABLE_TOOL_APPROVAL_MONITOR = True
    live_watcher.proxy_guard = MagicMock()
    live_watcher._sender_service = MagicMock()

    with (
        patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path),
        patch.object(live_watcher, "trigger_deeplink_reload") as mock_reload,
        patch.object(
            live_watcher, "heal_conversation", wraps=live_watcher.heal_conversation
        ) as spy_heal,
    ):
        # 1) Quota snapshot lines must update state without triggering heal
        live_watcher.process_log_line(
            "20261104-065907.309 [bg] [QuotaEnforcementServiceImpl.swift fetchQuotaEnforcement():122] "
            "CheckModeFeatureQuota: 3 modes disabled, 9 actions disabled"
        )
        live_watcher.process_log_line(
            "20261104-065907.309 [main] [ChatInputViewModel.swift] "
            "QuotaEnforcementServiceImpl: Auto-switched unavailable or over-quota model"
        )
        assert live_watcher.disabled_modes_count == 3
        assert live_watcher.disabled_actions_count == 9
        assert live_watcher.auto_switched_over_quota is True
        spy_heal.assert_not_called()

        # 2) User sends message in redacted existing chat -> Error 8 occurs
        live_watcher.process_log_line(
            "20261104-065909.748 [main] [ChatMessageSender.swift sendChatMessage():725] "
            "Message acknowledged: chat [REDACTED], message [REDACTED], index 12, delivery status: ok"
        )
        live_watcher.process_log_line(
            "20261104-065918.095 [bg] [ChatQueryHandler.swift processStreamResponses():1787] "
            "[Stream] [8.352s] Loop exited with ERROR after 3 responses: domain=com.google.iRPC.Error code=8"
        )

        # Must NOT reload via DeepLink, MUST send orange quota alert card once
        mock_reload.assert_not_called()
        spy_heal.assert_not_called()
        live_watcher._sender_service.send_card.assert_called_once()
        card_kwargs = live_watcher._sender_service.send_card.call_args.kwargs
        assert card_kwargs["status"] == "orange"
        assert "c_644357adee6d4a28" in card_kwargs["content"]
        assert "3 modes disabled, 9 actions disabled" in card_kwargs["content"]

        # 3) Trailing Failure diagnostics (code=8), agentModeTask: failed, and handleFailedUserMessage
        # within 5s causal window must be suppressed (no DeepLink reload, no duplicate card)
        live_watcher.process_log_line(
            "20261104-065918.095 [bg] [ChatQueryHandler.swift processStreamResponses():1790] "
            "Failure diagnostics: errorDomain=com.google.iRPC.Error, errorCode=8, isExistingConversation=true"
        )
        live_watcher.process_log_line(
            "20261104-065918.096 [main] [ChatQueryHandler.swift] agentModeTask: failed"
        )
        live_watcher.process_log_line(
            "20261104-065918.105 [main] [ChatStoreImpl.swift] handleFailedUserMessage: willWipeMessage=true"
        )
        spy_heal.assert_not_called()
        mock_reload.assert_not_called()
        assert live_watcher._sender_service.send_card.call_count == 1


def test_streaming_component_irpc_13_triggers_heal(watcher):
    line = (
        "20261104-053050.100 [bg] [ChatQueryHandler.swift processStreamResponses():1787] "
        "[Stream] Loop exited with ERROR: domain=com.google.iRPC.Error code=13"
    )
    with patch.object(watcher, "heal_conversation") as mock_heal:
        watcher.process_log_line(line)
        mock_heal.assert_called_once()
        assert "iRPC Error 13" in mock_heal.call_args[1]["reason"]


def test_repair_message_indices_idempotent_on_valid_permutation(watcher, tmp_path):
    db_path = tmp_path / "ChatInfo2.store"
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.execute(
            "CREATE TABLE ZCHATINFOSTOREDMODEL (ZCHATUUID TEXT, ZLASTUPDATEDTIME REAL);"
        )
        conn.execute(
            "CREATE TABLE ZCHATMESSAGESTOREDMODEL ("
            "Z_PK INTEGER PRIMARY KEY, ZCHATUUID TEXT, ZMESSAGEINDEX INTEGER, ZCREATEDTIME REAL);"
        )
        conn.execute(
            "INSERT INTO ZCHATINFOSTOREDMODEL VALUES ('c_644357adee6d4a28', 100.0);"
        )
        # Indices {0, 1, 2, 3} are already valid, even though PK=3 (idx=3) has earlier timestamp than PK=4 (idx=2)
        conn.executemany(
            "INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (?, 'c_644357adee6d4a28', ?, ?);",
            [
                (1, 0, 10.0),
                (2, 1, 20.0),
                (3, 3, 30.0),
                (4, 2, 31.0),
            ],
        )
    conn.close()

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        assert watcher.repair_message_indices("c_644357adee6d4a28") == 0
        conn = sqlite3.connect(str(db_path))
        rows = conn.execute(
            "SELECT Z_PK, ZMESSAGEINDEX FROM ZCHATMESSAGESTOREDMODEL ORDER BY Z_PK ASC"
        ).fetchall()
        conn.close()
        assert rows == [(1, 0), (2, 1), (3, 3), (4, 2)]

        # Corrupt one index to -1 -> repair_message_indices must heal to contiguous 0..3
        conn = sqlite3.connect(str(db_path))
        with conn:
            conn.execute(
                "UPDATE ZCHATMESSAGESTOREDMODEL SET ZMESSAGEINDEX=-1 WHERE Z_PK=4;"
            )
        conn.close()

        repaired = watcher.repair_message_indices("c_644357adee6d4a28")
        assert repaired > 0
        conn = sqlite3.connect(str(db_path))
        fixed_indices = [
            r[0]
            for r in conn.execute(
                "SELECT ZMESSAGEINDEX FROM ZCHATMESSAGESTOREDMODEL ORDER BY ZCREATEDTIME ASC, Z_PK ASC"
            ).fetchall()
        ]
        conn.close()
        assert fixed_indices == [0, 1, 2, 3]


def test_proxy_guard_manual_only_by_default_and_opt_in_failover():
    # 0) Default guard MUST respect Clash Verge manual-only policy and NEVER switch nodes
    default_guard = GoogleProxyGuard()
    assert default_guard.auto_switch is False
    with patch("subprocess.run") as mock_default_run:
        assert default_guard.check_and_heal(force=True) is True
        mock_default_run.assert_not_called()

    guard = GoogleProxyGuard(auto_switch=True)

    # 1) Single transient failure followed by retry success -> healthy, no switch
    with (
        patch.object(
            guard,
            "_probe_single",
            side_effect=[(False, "generate_204_failed(rc=28,code=000)"), (True, "ok")],
        ),
        patch("time.sleep"),
    ):
        assert guard._probe_google() is True

    # 2) HK redirect -> when auto_switch=True, penalizes current node & switches to next US node
    with (
        patch.object(guard, "MIHOMO_SOCK") as mock_sock,
        patch.object(
            guard,
            "_probe_single",
            return_value=(False, "hk_redirect:https://www.google.com.hk/"),
        ),
        patch.object(
            guard,
            "_get_google_group_state",
            return_value=(
                "高速隧道1x-美国04",
                ["高速隧道1x-美国04", "高速隧道1x-美国03", "专线2.5x-美国03"],
            ),
        ),
        patch("subprocess.run") as mock_run,
    ):
        mock_sock.exists.return_value = True
        mock_run.return_value.returncode = 0

        assert guard.check_and_heal(force=True) is True
        assert "高速隧道1x-美国04" in guard.unhealthy_until
        put_cmd = mock_run.call_args.args[0]
        assert (
            '"\\u9ad8\\u901f\\u96a7\\u90531x-\\u7f8e\\u56fd03"' in put_cmd[-1]
            or "高速隧道1x-美国03" in put_cmd[-1]
        )


def _pending_tool(w: GeminiSessionWatcher) -> Optional[str]:
    return w.pending_tool_name


def test_tool_approval_monitor_disabled_by_default(tmp_path: Path) -> None:
    db_path = tmp_path / "ChatInfo2.store"
    _create_mock_chat_store(db_path)

    live_watcher = GeminiSessionWatcher(dry_run=False)
    assert live_watcher.ENABLE_TOOL_APPROVAL_MONITOR is False
    live_watcher.proxy_guard = MagicMock()
    live_watcher._sender_service = MagicMock()

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        live_watcher.process_log_line(
            "20261105-060100.000 [bg] [DesktopToolServiceImpl.swift handleSessionRequest(_:coworkContext:):338] "
            "[ClientTools] Executing function call: replace_file_content"
        )
        assert _pending_tool(live_watcher) is None
        assert live_watcher.check_pending_tool_approval(now=1000.0) is False
        live_watcher._sender_service.send_card.assert_not_called()


def test_fast_or_approved_tools_do_not_trigger_approval_alert(tmp_path: Path) -> None:
    db_path = tmp_path / "ChatInfo2.store"
    _create_mock_chat_store(db_path)

    live_watcher = GeminiSessionWatcher(dry_run=False)
    live_watcher.ENABLE_TOOL_APPROVAL_MONITOR = True
    live_watcher.proxy_guard = MagicMock()
    live_watcher._sender_service = MagicMock()

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        # 1) Fast unprompted tool (list_mcp) finishes immediately -> no alert
        live_watcher.process_log_line(
            "20261105-060000.000 [bg] [DesktopToolServiceImpl.swift handleSessionRequest(_:coworkContext:):338] "
            "[ClientTools] Executing function call: list_mcp"
        )
        t0 = live_watcher.pending_tool_since
        assert _pending_tool(live_watcher) == "list_mcp"
        live_watcher.process_log_line(
            "20261105-060000.003 [bg] [DesktopToolServiceImpl.swift handleSessionRequest(_:coworkContext:):389] "
            "[ClientTools] Sending RobinOpResult with 1 response(s)"
        )
        assert _pending_tool(live_watcher) is None
        assert live_watcher.check_pending_tool_approval(now=t0 + 10.0) is False

        # 2) Long-running command AFTER approval enters CommandTool.swift immediately -> must NOT false-alert
        live_watcher.process_log_line(
            "20261105-060010.000 [bg] [DesktopToolServiceImpl.swift handleSessionRequest(_:coworkContext:):338] "
            "[ClientTools] Executing function call: run_command"
        )
        t1 = live_watcher.pending_tool_since
        live_watcher.process_log_line(
            "20261105-060010.020 [bg] [CommandTool.swift execute(args:context:):120] "
            "[ClientTools] Run command: pytest -v"
        )
        assert _pending_tool(live_watcher) is None
        assert live_watcher.check_pending_tool_approval(now=t1 + 30.0) is False
        live_watcher._sender_service.send_card.assert_not_called()


def test_pending_tool_approval_alerts_once_and_resets_on_session_end(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "ChatInfo2.store"
    _create_mock_chat_store(db_path)

    live_watcher = GeminiSessionWatcher(dry_run=False)
    live_watcher.ENABLE_TOOL_APPROVAL_MONITOR = True
    live_watcher.proxy_guard = MagicMock()
    live_watcher._sender_service = MagicMock()

    with patch("scripts.gemini_daemon.get_active_store_path", return_value=db_path):
        live_watcher.process_log_line(
            "20261105-060100.000 [bg] [DesktopToolServiceImpl.swift handleSessionRequest(_:coworkContext:):338] "
            "[ClientTools] Executing function call: replace_file_content"
        )
        t0 = live_watcher.pending_tool_since
        assert _pending_tool(live_watcher) == "replace_file_content"
        assert live_watcher.active_chat_uuid == "c_644357adee6d4a28"

        # Before 4.0s threshold -> no card
        assert live_watcher.check_pending_tool_approval(now=t0 + 2.0) is False
        live_watcher._sender_service.send_card.assert_not_called()

        # Past 4.0s threshold -> yellow reminder card sent once
        assert live_watcher.check_pending_tool_approval(now=t0 + 4.5) is True
        live_watcher._sender_service.send_card.assert_called_once()
        card_kwargs = live_watcher._sender_service.send_card.call_args.kwargs
        assert card_kwargs["status"] == "yellow"
        assert card_kwargs["title"] == "⏳ Gemini 等待人工授权提醒"
        assert "replace_file_content" in card_kwargs["content"]
        assert "c_644357adee6d4a28" in card_kwargs["content"]

        # Still waiting at t0 + 15.0s -> must NOT spam duplicate cards for same pending call
        assert live_watcher.check_pending_tool_approval(now=t0 + 15.0) is False
        assert live_watcher._sender_service.send_card.call_count == 1

        # RemoteControlServiceImpl session stop (even though in EXCLUDED_LOG_PATTERNS) must clear pending state
        live_watcher.process_log_line(
            "20261105-060120.000 [main] [RemoteControlServiceImpl.swift stopSession():210] "
            "[RemoteControl] Explicitly stopping session"
        )
        assert _pending_tool(live_watcher) is None

        # Subsequent blocked tool after cooldown triggers a fresh reminder card
        live_watcher._update_tool_approval_state(
            "20261105-060130.000 [bg] [DesktopToolServiceImpl.swift handleSessionRequest(_:coworkContext:):338] "
            "[ClientTools] Executing function call: run_command",
            now=t0 + 30.0,
        )
        assert live_watcher.check_pending_tool_approval(now=t0 + 35.0) is True
        assert live_watcher._sender_service.send_card.call_count == 2
