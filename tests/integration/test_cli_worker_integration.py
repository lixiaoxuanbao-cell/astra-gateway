"""
CLI Worker 集成测试（T011 异步架构版）

测试场景：
- T9: 首次对话流程（无现有 session）
- T10: Resume 流程（有现有 session、启动失败）
- T11: 多用户并发（无 race condition）

架构说明（T011 改造后）：
process_message 不再同步等待 CLI 输出：
1. _get_gateway_session 查询 existing_csid
2. execute_cli_async 启动 CLI 进程，返回 AsyncCLIContext（无输出）
3. 消息标记为已处理
输出推送由 ~/.claude/hooks/transcript_watcher.py 完成（不在本层处理）。

集成测试策略：
- Mock _get_gateway_session 模拟数据库查询
- Mock execute_cli_async 模拟进程启动（返回 AsyncCLIContext 或 None）
- Mock _push_error / mark_as_processed
- 重点验证 process_message 的路由正确性与 resume/new 分支
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import pytest

from src.models.gateway_session import GatewaySession
from src.processors.claude_code.cli_worker import AsyncCLIContext, ClaudeCLIWorker

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def reset_sender_service_singleton():
    """每个测试前重置 SenderService 单例状态"""
    from src.services import sender_service as mod

    mod.SenderService._instance = None
    mod._sender_service = None
    yield
    mod.SenderService._instance = None
    mod._sender_service = None


@pytest.fixture()
def mock_sender_service():
    """Mock SenderService 实例"""
    sender = MagicMock()
    sender.send_card.return_value = MagicMock(success=True)
    return sender


@pytest.fixture()
def cli_worker(mock_sender_service):
    """创建 CLI Worker 实例（跳过 BaseRPABridge 的 singleton lock）"""
    with patch("src.processors.base_rpa.fcntl"):
        with patch("src.processors.base_rpa.MessageBus"):
            with patch(
                "src.processors.claude_code.cli_worker.SenderService",
                return_value=mock_sender_service,
            ):
                with patch.object(ClaudeCLIWorker, "_acquire_singleton_lock"):
                    with patch.object(
                        ClaudeCLIWorker,
                        "_resolve_consumer_id",
                        return_value="claude_code",
                    ):
                        worker = ClaudeCLIWorker()
                        worker.sender = mock_sender_service
                        yield worker


@pytest.fixture()
def mock_gateway_session():
    """创建 Mock GatewaySession 对象（用于 _get_gateway_session 返回值）"""
    session = MagicMock(spec=GatewaySession)
    session.session_id = "gw_sess_test_001"
    session.bot_id = "astra"
    session.chat_id = "chat_user_alice"
    session.consumer_id = "claude_code"
    session.consumer_session_id = None  # 默认无 csid
    session.status = "active"
    return session


@pytest.fixture()
def mock_gateway_session_with_csid():
    """创建已有 consumer_session_id 的 Mock GatewaySession"""
    session = MagicMock(spec=GatewaySession)
    session.session_id = "gw_sess_test_002"
    session.bot_id = "astra"
    session.chat_id = "chat_user_alice"
    session.consumer_id = "claude_code"
    session.consumer_session_id = "cli_existing_session_xyz"
    session.status = "active"
    return session


def make_context(
    session_id=None,
    message_id="msg_default",
    bot_id="astra",
    chat_id="chat_user_alice",
):
    """构造 AsyncCLIContext（process 用 Mock 代替真实 Popen）"""
    return AsyncCLIContext(
        process=MagicMock(),
        session_id=session_id,
        jsonl_path=None,
        message_id=message_id,
        bot_id=bot_id,
        chat_id=chat_id,
    )


# ---------------------------------------------------------------------------
# T9: 首次对话流程测试
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestFirstConversation:
    """T9: 首次对话流程测试"""

    def test_first_conversation_creates_new_session(
        self, cli_worker, mock_sender_service, mock_gateway_session
    ):
        """
        T9.1: 发送消息（无现有 session）-> 新会话启动

        验证点：
        - execute_cli_async 以 csid=None 调用（新会话）
        - 消息标记为已处理
        """
        message = {
            "message_id": "msg_first_001",
            "text": "Hello, this is my first message",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_gateway_session
        ):
            with patch.object(
                cli_worker, "execute_cli_async", return_value=make_context()
            ) as mock_exec:
                with patch.object(
                    cli_worker, "mark_as_processed", return_value=True
                ) as mock_mark:
                    result = cli_worker.process_message(message)

        assert result is True

        # execute_cli_async 以新会话参数调用
        mock_exec.assert_called_once()
        kwargs = mock_exec.call_args[1]
        assert kwargs["text"] == "Hello, this is my first message"
        assert kwargs["message_id"] == "msg_first_001"
        assert kwargs["bot_id"] == "astra"
        assert kwargs["chat_id"] == "chat_user_alice"
        assert kwargs["csid"] is None

        mock_mark.assert_called_once_with("msg_first_001")

    def test_first_conversation_no_gateway_session(
        self, cli_worker, mock_sender_service
    ):
        """
        T9.2: 无 GatewaySession 时的处理

        验证点：
        - 仍然能启动 CLI（csid=None）
        """
        message = {
            "message_id": "msg_no_gw_001",
            "text": "Message without GatewaySession",
            "bot_id": "unknown_bot",
            "chat_id": "unknown_chat",
        }

        with patch.object(cli_worker, "_get_gateway_session", return_value=None):
            with patch.object(
                cli_worker, "execute_cli_async", return_value=make_context()
            ) as mock_exec:
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True

        mock_exec.assert_called_once()
        kwargs = mock_exec.call_args[1]
        assert kwargs["bot_id"] == "unknown_bot"
        assert kwargs["chat_id"] == "unknown_chat"
        assert kwargs["csid"] is None

    def test_first_conversation_long_input_passes_through(
        self, cli_worker, mock_sender_service, mock_gateway_session
    ):
        """
        T9.3: 超长输入原样传递

        验证点：
        - process_message 层不截断输入，完整传给 execute_cli_async
        """
        long_text = "x" * 5000
        message = {
            "message_id": "msg_truncate_001",
            "text": long_text,
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_gateway_session
        ):
            with patch.object(
                cli_worker, "execute_cli_async", return_value=make_context()
            ) as mock_exec:
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True
        kwargs = mock_exec.call_args[1]
        assert kwargs["text"] == long_text
        assert len(kwargs["text"]) == 5000

    def test_first_conversation_cli_launch_failure(
        self, cli_worker, mock_sender_service, mock_gateway_session
    ):
        """
        T9.4: CLI 进程启动失败（execute_cli_async 返回 None）

        验证点：
        - 推送错误通知（_push_error）
        - 消息仍标记为已处理，返回 True
        """
        message = {
            "message_id": "msg_launch_fail",
            "text": "Query without session",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_gateway_session
        ):
            with patch.object(cli_worker, "execute_cli_async", return_value=None):
                with patch.object(cli_worker, "_push_error") as mock_push:
                    with patch.object(
                        cli_worker, "mark_as_processed", return_value=True
                    ) as mock_mark:
                        result = cli_worker.process_message(message)

        assert result is True

        mock_push.assert_called_once()
        assert mock_push.call_args[0][0] == "astra"
        assert mock_push.call_args[0][1] == "chat_user_alice"
        mock_mark.assert_called_once_with("msg_launch_fail")


# ---------------------------------------------------------------------------
# T10: Resume 流程测试
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestResumeFlow:
    """T10: Resume 流程测试"""

    def test_resume_success_with_existing_csid(
        self, cli_worker, mock_sender_service, mock_gateway_session_with_csid
    ):
        """
        T10.1: 有现有有效 session -> resume 启动

        验证点：
        - execute_cli_async 以 csid 调用（--resume）
        - 不重新绑定 session
        """
        message = {
            "message_id": "msg_resume_001",
            "text": "Continue our discussion",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker,
            "_get_gateway_session",
            return_value=mock_gateway_session_with_csid,
        ):
            with patch.object(
                cli_worker,
                "execute_cli_async",
                return_value=make_context(session_id="cli_existing_session_xyz"),
            ) as mock_exec:
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True

        # resume：csid 传递给 execute_cli_async
        mock_exec.assert_called_once()
        kwargs = mock_exec.call_args[1]
        assert kwargs["text"] == "Continue our discussion"
        assert kwargs["csid"] == "cli_existing_session_xyz"

    def test_resume_launch_failure(
        self, cli_worker, mock_sender_service, mock_gateway_session_with_csid
    ):
        """
        T10.2: resume 启动失败（进程启动异常，execute_cli_async 返回 None）

        验证点：
        - 推送错误通知
        - 不绑定 session
        - 返回 True（消息已消费，不重试）
        """
        message = {
            "message_id": "msg_resume_fail_001",
            "text": "Start fresh",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker,
            "_get_gateway_session",
            return_value=mock_gateway_session_with_csid,
        ):
            with patch.object(cli_worker, "execute_cli_async", return_value=None):
                with patch.object(cli_worker, "_push_error") as mock_push:
                    with patch.object(
                        cli_worker, "_bind_consumer_session"
                    ) as mock_bind:
                        with patch.object(
                            cli_worker,
                            "mark_as_processed",
                            return_value=True,
                        ):
                            result = cli_worker.process_message(message)

        assert result is True

        mock_push.assert_called_once()
        mock_bind.assert_not_called()
        mock_sender_service.send_card.assert_not_called()

    def test_resume_all_attempts_fail(
        self, cli_worker, mock_sender_service, mock_gateway_session_with_csid
    ):
        """
        T10.3: CLI 持续失败（异步架构：单次启动失败即错误路径）

        验证点：
        - 返回 True（消息标记已处理，避免重复投递）
        - 不推送输出卡片
        - 不绑定 session
        """
        message = {
            "message_id": "msg_all_fail_001",
            "text": "This will fail",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker,
            "_get_gateway_session",
            return_value=mock_gateway_session_with_csid,
        ):
            with patch.object(cli_worker, "execute_cli_async", return_value=None):
                with patch.object(cli_worker, "_push_error"):
                    with patch.object(
                        cli_worker, "_bind_consumer_session"
                    ) as mock_bind:
                        with patch.object(
                            cli_worker, "mark_as_processed", return_value=True
                        ):
                            result = cli_worker.process_message(message)

        assert result is True
        mock_sender_service.send_card.assert_not_called()
        mock_bind.assert_not_called()

    def test_resume_with_none_csid_in_session(
        self, cli_worker, mock_sender_service, mock_gateway_session
    ):
        """
        T10.4: GatewaySession 存在但 consumer_session_id 为 None

        验证点：
        - 直接新开会话（csid=None）
        """
        message = {
            "message_id": "msg_none_csid",
            "text": "First message with session",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_gateway_session
        ):
            with patch.object(
                cli_worker, "execute_cli_async", return_value=make_context()
            ) as mock_exec:
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True

        mock_exec.assert_called_once()
        assert mock_exec.call_args[1]["csid"] is None


# ---------------------------------------------------------------------------
# T11: 多用户并发测试
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestConcurrentUsers:
    """T11: 多用户并发测试"""

    def test_concurrent_users_no_race_condition(self, cli_worker, mock_sender_service):
        """
        T11.1: 两个用户同时发消息 -> 验证路由不串

        验证点：
        - Alice 的 csid/chat 对应 Alice 的 execute 调用
        - Bob 的 csid/chat 对应 Bob 的 execute 调用
        """
        alice_session = MagicMock(spec=GatewaySession)
        alice_session.consumer_session_id = "cli_alice_session"
        alice_session.bot_id = "astra"
        alice_session.chat_id = "chat_user_alice"

        bob_session = MagicMock(spec=GatewaySession)
        bob_session.consumer_session_id = "cli_bob_session"
        bob_session.bot_id = "astra"
        bob_session.chat_id = "chat_user_bob"

        alice_message = {
            "message_id": "msg_alice_001",
            "text": "Alice's question",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }
        bob_message = {
            "message_id": "msg_bob_001",
            "text": "Bob's question",
            "bot_id": "astra",
            "chat_id": "chat_user_bob",
        }

        # 记录 execute_cli_async 调用
        exec_calls = []

        def process(session, message):
            with patch.object(cli_worker, "_get_gateway_session", return_value=session):
                with patch.object(
                    cli_worker,
                    "execute_cli_async",
                    side_effect=lambda **kw: (
                        exec_calls.append(kw),
                        make_context(
                            session_id=kw["csid"],
                            message_id=kw["message_id"],
                            bot_id=kw["bot_id"],
                            chat_id=kw["chat_id"],
                        ),
                    )[-1],
                ):
                    with patch.object(
                        cli_worker, "mark_as_processed", return_value=True
                    ):
                        return cli_worker.process_message(message)

        with ThreadPoolExecutor(max_workers=2) as executor:
            alice_future = executor.submit(process, alice_session, alice_message)
            bob_future = executor.submit(process, bob_session, bob_message)
            assert alice_future.result() is True
            assert bob_future.result() is True

        # 路由不串：text/chat/csid 一一对应
        assert len(exec_calls) == 2
        by_chat = {kw["chat_id"]: kw for kw in exec_calls}
        assert by_chat["chat_user_alice"]["csid"] == "cli_alice_session"
        assert by_chat["chat_user_alice"]["text"] == "Alice's question"
        assert by_chat["chat_user_bob"]["csid"] == "cli_bob_session"
        assert by_chat["chat_user_bob"]["text"] == "Bob's question"

    def test_concurrent_new_sessions_unique_launch(
        self, cli_worker, mock_sender_service
    ):
        """
        T11.2: 两个新用户同时发消息 -> 验证各自独立启动

        验证点：
        - 各自以 csid=None 启动
        - 消息路由不串
        """
        alice_session = MagicMock(spec=GatewaySession)
        alice_session.consumer_session_id = None
        alice_session.bot_id = "astra"
        alice_session.chat_id = "chat_concurrent_alice"

        bob_session = MagicMock(spec=GatewaySession)
        bob_session.consumer_session_id = None
        bob_session.bot_id = "astra"
        bob_session.chat_id = "chat_concurrent_bob"

        alice_message = {
            "message_id": "msg_concurrent_alice",
            "text": "New user Alice",
            "bot_id": "astra",
            "chat_id": "chat_concurrent_alice",
        }
        bob_message = {
            "message_id": "msg_concurrent_bob",
            "text": "New user Bob",
            "bot_id": "astra",
            "chat_id": "chat_concurrent_bob",
        }

        exec_calls = []

        def process(session, message):
            with patch.object(cli_worker, "_get_gateway_session", return_value=session):
                with patch.object(
                    cli_worker,
                    "execute_cli_async",
                    side_effect=lambda **kw: (
                        exec_calls.append(kw),
                        make_context(
                            message_id=kw["message_id"],
                            bot_id=kw["bot_id"],
                            chat_id=kw["chat_id"],
                        ),
                    )[-1],
                ):
                    with patch.object(
                        cli_worker, "mark_as_processed", return_value=True
                    ):
                        result = cli_worker.process_message(message)
                        return result

        with ThreadPoolExecutor(max_workers=2) as executor:
            alice_future = executor.submit(process, alice_session, alice_message)
            bob_future = executor.submit(process, bob_session, bob_message)
            assert alice_future.result() is True
            assert bob_future.result() is True

        assert len(exec_calls) == 2
        by_chat = {kw["chat_id"]: kw for kw in exec_calls}
        assert by_chat["chat_concurrent_alice"]["message_id"] == "msg_concurrent_alice"
        assert by_chat["chat_concurrent_bob"]["message_id"] == "msg_concurrent_bob"
        assert all(kw["csid"] is None for kw in exec_calls)

    def test_thread_safety_execute_cli_calls(self, cli_worker, mock_sender_service):
        """
        T11.3: 线程安全验证 - 多线程并发执行

        验证点：
        - execute_cli_async 调用参数正确（text/csid/chat 一一对应）
        - 无参数串用
        """
        sessions = []
        for i in range(5):
            s = MagicMock(spec=GatewaySession)
            s.consumer_session_id = f"cli_thread_{i}"
            s.bot_id = "astra"
            s.chat_id = f"chat_thread_{i}"
            sessions.append(s)

        exec_calls = []
        lock = threading.Lock()

        def mock_execute_async(**kwargs):
            with lock:
                exec_calls.append(kwargs)
            return make_context(
                session_id=kwargs["csid"],
                message_id=kwargs["message_id"],
                bot_id=kwargs["bot_id"],
                chat_id=kwargs["chat_id"],
            )

        def process_message(idx):
            message = {
                "message_id": f"msg_thread_{idx}",
                "text": f"Thread {idx} message",
                "bot_id": "astra",
                "chat_id": f"chat_thread_{idx}",
            }
            with patch.object(
                cli_worker, "_get_gateway_session", return_value=sessions[idx]
            ):
                with patch.object(
                    cli_worker, "execute_cli_async", side_effect=mock_execute_async
                ):
                    with patch.object(
                        cli_worker, "mark_as_processed", return_value=True
                    ):
                        return cli_worker.process_message(message)

        threads = [
            threading.Thread(target=process_message, args=(i,)) for i in range(5)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 每个线程的调用参数精确匹配（无串用）
        assert len(exec_calls) == 5
        for i in range(5):
            kw = next(k for k in exec_calls if k["message_id"] == f"msg_thread_{i}")
            assert kw["text"] == f"Thread {i} message"
            assert kw["chat_id"] == f"chat_thread_{i}"
            assert kw["csid"] == f"cli_thread_{i}"


# ---------------------------------------------------------------------------
# 边界场景测试
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestEdgeCases:
    """边界场景测试"""

    def test_empty_message_text(self, cli_worker, mock_sender_service):
        """
        空消息处理

        验证点：
        - 不启动 CLI
        - 直接标记为处理完成
        - 不推送输出
        """
        message = {
            "message_id": "msg_empty_001",
            "text": "",
            "bot_id": "astra",
            "chat_id": "chat_empty",
        }

        with patch.object(cli_worker, "execute_cli_async") as mock_exec:
            with patch.object(
                cli_worker, "mark_as_processed", return_value=True
            ) as mock_mark:
                result = cli_worker.process_message(message)

        assert result is True
        mock_mark.assert_called_once_with("msg_empty_001")
        mock_exec.assert_not_called()
        mock_sender_service.send_card.assert_not_called()

    def test_whitespace_only_message(self, cli_worker, mock_sender_service):
        """
        仅空格的消息

        验证点：
        - strip() 后为空，不启动 CLI
        """
        message = {
            "message_id": "msg_whitespace_001",
            "text": "   \n\t  ",
            "bot_id": "astra",
            "chat_id": "chat_whitespace",
        }

        with patch.object(cli_worker, "execute_cli_async") as mock_exec:
            with patch.object(
                cli_worker, "mark_as_processed", return_value=True
            ) as mock_mark:
                result = cli_worker.process_message(message)

        assert result is True
        mock_mark.assert_called_once_with("msg_whitespace_001")
        mock_exec.assert_not_called()
        mock_sender_service.send_card.assert_not_called()

    def test_cli_launch_exception_handled(
        self, cli_worker, mock_sender_service, mock_gateway_session
    ):
        """
        CLI 启动异常处理（原超时场景，异步架构下由 execute_cli_async 捕获）

        验证点：
        - execute_cli_async 抛出的异常被其内部捕获返回 None
        - process_message 走错误路径，不崩溃
        """
        message = {
            "message_id": "msg_timeout_001",
            "text": "Long running task",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        # 模拟 Popen 抛异常被捕获后的 None 返回
        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_gateway_session
        ):
            with patch.object(cli_worker, "execute_cli_async", return_value=None):
                with patch.object(cli_worker, "_push_error") as mock_push:
                    result = cli_worker.process_message(message)

        assert result is True
        mock_push.assert_called_once()
        mock_sender_service.send_card.assert_not_called()

    def test_sender_service_failure_not_blocking(
        self, cli_worker, mock_sender_service, mock_gateway_session
    ):
        """
        SenderService 发送失败

        验证点（异步架构）：
        - 本层不做输出推送，send_card 不被调用
        - CLI 启动成功即视为消息处理成功
        """
        message = {
            "message_id": "msg_sender_fail_001",
            "text": "Test sender failure",
            "bot_id": "astra",
            "chat_id": "chat_user_alice",
        }

        mock_sender_service.send_card.side_effect = RuntimeError("Network error")

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_gateway_session
        ):
            with patch.object(
                cli_worker, "execute_cli_async", return_value=make_context()
            ):
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True
        mock_sender_service.send_card.assert_not_called()

    def test_missing_bot_id_or_chat_id(self, cli_worker, mock_sender_service):
        """
        缺少 bot_id 或 chat_id

        验证点：
        - 流程不崩溃，消息正常消费
        - 本层不推送输出
        """
        message = {
            "message_id": "msg_missing_params",
            "text": "Missing parameters",
            "bot_id": "",  # 空 bot_id
            "chat_id": "chat_test",
        }

        with patch.object(cli_worker, "_get_gateway_session", return_value=None):
            with patch.object(
                cli_worker, "execute_cli_async", return_value=make_context()
            ):
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True
        mock_sender_service.send_card.assert_not_called()


# ---------------------------------------------------------------------------
# 运行测试命令
# ---------------------------------------------------------------------------
# pytest tests/integration/test_cli_worker_integration.py -v --tb=short
# pytest tests/integration/test_cli_worker_integration.py -v -k "T9" --tb=short
# pytest tests/integration/test_cli_worker_integration.py -v -k "T10" --tb=short
# pytest tests/integration/test_cli_worker_integration.py -v -k "T11" --tb=short
