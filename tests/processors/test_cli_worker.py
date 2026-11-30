"""
ClaudeCLIWorker 单元测试

测试 execute_cli 和 process_message 方法。

测试策略：
- Mock subprocess.run 模拟 CLI 执行
- Mock _get_gateway_session 模拟数据库查询
- Mock SenderService.send_card 模拟消息发送
"""

import json
import subprocess
from unittest.mock import MagicMock, Mock, patch

import pytest

from src.processors.claude_code.cli_worker import ClaudeCLIWorker, CLIResult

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


# ---------------------------------------------------------------------------
# T7: execute_cli 测试
# ---------------------------------------------------------------------------


class TestExecuteCLI:
    """execute_cli 方法测试"""

    def test_execute_cli_new_session(self, cli_worker):
        """无 csid，新开会话"""
        mock_result = Mock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps(
            {"result": "Hello from Claude!", "session_id": "session_abc123"}
        )
        mock_result.stderr = ""

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = cli_worker.execute_cli("Hello", csid=None)

        assert result.success is True
        assert result.output == "Hello from Claude!"
        assert result.session_id == "session_abc123"
        assert result.error is None

        # 验证命令参数
        mock_run.assert_called_once()
        call_args = mock_run.call_args[0][0]
        assert call_args == [
            "claude",
            "-p",
            "Hello",
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ]
        assert "--resume" not in call_args

    def test_execute_cli_resume_success(self, cli_worker):
        """有 csid，resume 成功"""
        csid = "existing_session_xyz789"
        mock_result = Mock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps(
            {"result": "Continuing conversation...", "session_id": csid}
        )
        mock_result.stderr = ""

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = cli_worker.execute_cli("Continue", csid=csid)

        assert result.success is True
        assert result.output == "Continuing conversation..."
        assert result.session_id == csid

        # 验证命令包含 --resume
        call_args = mock_run.call_args[0][0]
        assert "--resume" in call_args
        assert csid in call_args

    def test_execute_cli_resume_failed(self, cli_worker):
        """有 csid，resume 失败（returncode != 0）"""
        csid = "invalid_session_bad"
        mock_result = Mock()
        mock_result.returncode = 1
        mock_result.stdout = ""
        mock_result.stderr = "Session not found or expired"

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = cli_worker.execute_cli("Retry", csid=csid)

        assert result.success is False
        assert result.output is None
        assert result.session_id is None
        assert "Session not found" in result.error

    def test_execute_cli_timeout(self, cli_worker):
        """超时测试"""
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["claude"], timeout=300),
        ) as mock_run:
            result = cli_worker.execute_cli("Long task", csid=None, timeout=300)

        assert result.success is False
        assert "timeout" in result.error.lower()
        assert "300" in result.error

    def test_execute_cli_json_parse_error(self, cli_worker):
        """JSON 解析失败"""
        mock_result = Mock()
        mock_result.returncode = 0
        mock_result.stdout = "Not a valid JSON response"
        mock_result.stderr = ""

        with patch("subprocess.run", return_value=mock_result):
            result = cli_worker.execute_cli("Hello", csid=None)

        assert result.success is False
        assert "JSON parse error" in result.error
        assert result.output == "Not a valid JSON response"  # 原始输出保留

    def test_execute_cli_stderr_error(self, cli_worker):
        """stderr 包含错误信息"""
        mock_result = Mock()
        mock_result.returncode = 2
        mock_result.stdout = ""
        mock_result.stderr = "API rate limit exceeded"

        with patch("subprocess.run", return_value=mock_result):
            result = cli_worker.execute_cli("Query", csid=None)

        assert result.success is False
        assert "rate limit" in result.error.lower()

    def test_execute_cli_generic_exception(self, cli_worker):
        """通用异常处理"""
        with patch("subprocess.run", side_effect=RuntimeError("Unexpected error")):
            result = cli_worker.execute_cli("Test", csid=None)

        assert result.success is False
        assert "Unexpected error" in result.error


# ---------------------------------------------------------------------------
# T8: process_message 测试
# ---------------------------------------------------------------------------


class TestProcessMessage:
    """process_message 方法测试"""

    def test_process_message_first_conversation(self, cli_worker):
        """首次对话，无 csid"""
        message = {
            "message_id": "msg_001",
            "text": "Hello Claude",
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        # Mock _get_gateway_session 返回 None（无历史会话）
        with patch.object(cli_worker, "_get_gateway_session", return_value=None):
            # Mock execute_cli 返回成功
            cli_result = CLIResult(
                success=True,
                output="Hello! How can I help?",
                session_id="new_session_abc",
            )
            with patch.object(cli_worker, "execute_cli", return_value=cli_result):
                with patch.object(cli_worker, "_bind_consumer_session"):
                    with patch.object(cli_worker, "_push_output"):
                        with patch.object(
                            cli_worker, "mark_as_processed", return_value=True
                        ):
                            result = cli_worker.process_message(message)

        assert result is True

    def test_process_message_resume_success(self, cli_worker):
        """resume 成功（当前实现使用 execute_cli_async）"""
        message = {
            "message_id": "msg_002",
            "text": "Continue our discussion",
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        # Mock GatewaySession 有 consumer_session_id
        mock_session = MagicMock()
        mock_session.consumer_session_id = "existing_session_123"

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_session
        ):
            # Mock execute_cli_async 返回 CLI context
            mock_context = {"pid": 1234, "session_id": "existing_session_123"}
            with patch.object(
                cli_worker, "execute_cli_async", return_value=mock_context
            ) as mock_exec_async:
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True
        # 验证 execute_cli_async 被调用（当前实现使用异步版本）
        mock_exec_async.assert_called_once()
        call_kwargs = mock_exec_async.call_args[1]
        assert call_kwargs["text"] == "Continue our discussion"
        assert call_kwargs["csid"] == "existing_session_123"

    def test_process_message_resume_failed_then_new(self, cli_worker):
        """resume 失败后新开（当前实现使用 execute_cli_async）"""
        message = {
            "message_id": "msg_003",
            "text": "Start fresh",
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        # Mock GatewaySession 有 consumer_session_id
        mock_session = MagicMock()
        mock_session.consumer_session_id = "expired_session_old"

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_session
        ):
            # Mock execute_cli_async 返回 CLI context（当前实现不处理 resume 失败回退）
            mock_context = {"pid": 5678, "session_id": "expired_session_old"}
            with patch.object(
                cli_worker, "execute_cli_async", return_value=mock_context
            ) as mock_exec_async:
                with patch.object(cli_worker, "mark_as_processed", return_value=True):
                    result = cli_worker.process_message(message)

        assert result is True
        # 当前实现不会在 resume 失败时自动回退到 new 模式
        # execute_cli_async 只被调用一次，使用现有的 csid
        mock_exec_async.assert_called_once()
        call_kwargs = mock_exec_async.call_args[1]
        assert call_kwargs["csid"] == "expired_session_old"

    def test_process_message_empty_text(self, cli_worker):
        """空消息处理"""
        message = {
            "message_id": "msg_004",
            "text": "",  # 空文本
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        with patch.object(
            cli_worker, "mark_as_processed", return_value=True
        ) as mock_mark:
            result = cli_worker.process_message(message)

        assert result is True
        mock_mark.assert_called_once_with("msg_004")

    def test_process_message_whitespace_only(self, cli_worker):
        """仅包含空格的消息"""
        message = {
            "message_id": "msg_005",
            "text": "   \n\t  ",  # 仅空格和换行
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        with patch.object(
            cli_worker, "mark_as_processed", return_value=True
        ) as mock_mark:
            result = cli_worker.process_message(message)

        assert result is True
        mock_mark.assert_called_once_with("msg_005")

    def test_process_message_all_failures(self, cli_worker):
        """所有执行尝试都失败（当前实现：execute_cli_async 返回 None 时返回 True）"""
        message = {
            "message_id": "msg_006",
            "text": "Broken request",
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        mock_session = MagicMock()
        mock_session.consumer_session_id = "session_x"

        with patch.object(
            cli_worker, "_get_gateway_session", return_value=mock_session
        ):
            # Mock execute_cli_async 返回 None（CLI 启动失败）
            with patch.object(cli_worker, "execute_cli_async", return_value=None):
                with patch.object(cli_worker, "_push_error") as mock_push_error:
                    with patch.object(
                        cli_worker, "mark_as_processed", return_value=True
                    ):
                        result = cli_worker.process_message(message)

        # 当前实现：即使 CLI 启动失败也返回 True（已推送错误通知）
        assert result is True
        # 验证错误推送被调用
        mock_push_error.assert_called_once()

    def test_process_message_no_session_id_in_result(self, cli_worker):
        """CLI 返回成功但无 session_id"""
        message = {
            "message_id": "msg_007",
            "text": "Query without session",
            "bot_id": "astra",
            "chat_id": "chat_xyz",
        }

        with patch.object(cli_worker, "_get_gateway_session", return_value=None):
            # Mock execute_cli 成功但无 session_id
            cli_result = CLIResult(
                success=True,
                output="Response without session tracking",
                session_id=None,
            )
            with patch.object(cli_worker, "execute_cli", return_value=cli_result):
                # _bind_consumer_session 不应该被调用
                with patch.object(cli_worker, "_bind_consumer_session") as mock_bind:
                    with patch.object(cli_worker, "_push_output"):
                        with patch.object(
                            cli_worker, "mark_as_processed", return_value=True
                        ):
                            result = cli_worker.process_message(message)

        assert result is True
        # 无 session_id 时不应绑定
        mock_bind.assert_not_called()


# ---------------------------------------------------------------------------
# _push_output 测试
# ---------------------------------------------------------------------------


class TestPushOutput:
    """_push_output 方法测试"""

    def test_push_output_success(self, cli_worker, mock_sender_service):
        """成功推送输出"""
        cli_worker._push_output("astra", "chat_123", "AI response here")

        mock_sender_service.send_card.assert_called_once()
        call_kwargs = mock_sender_service.send_card.call_args[1]
        assert call_kwargs["bot_id"] == "astra"
        assert call_kwargs["chat_id"] == "chat_123"
        assert call_kwargs["title"] == "AI 回复"
        assert "AI response" in call_kwargs["content"]

    def test_push_output_truncates_long_content(self, cli_worker, mock_sender_service):
        """截断超长输出"""
        long_output = "x" * 50000  # 超过 40000 字符

        cli_worker._push_output("astra", "chat_123", long_output)

        call_kwargs = mock_sender_service.send_card.call_args[1]
        assert len(call_kwargs["content"]) <= 40020  # 40000 + 截断提示
        assert "... (输出已截断)" in call_kwargs["content"]

    def test_push_output_empty_content(self, cli_worker, mock_sender_service):
        """空内容不发送"""
        cli_worker._push_output("astra", "chat_123", "")

        mock_sender_service.send_card.assert_not_called()

    def test_push_output_missing_params(self, cli_worker, mock_sender_service):
        """缺少必要参数不发送"""
        cli_worker._push_output("", "chat_123", "content")
        mock_sender_service.send_card.assert_not_called()

        cli_worker._push_output("astra", "", "content")
        mock_sender_service.send_card.assert_not_called()

    def test_push_output_handles_sender_exception(
        self, cli_worker, mock_sender_service
    ):
        """发送异常时优雅处理"""
        mock_sender_service.send_card.side_effect = RuntimeError("Network error")

        # 应不抛出异常
        cli_worker._push_output("astra", "chat_123", "test content")


# ---------------------------------------------------------------------------
# _bind_consumer_session 测试
# ---------------------------------------------------------------------------


class TestBindConsumerSession:
    """_bind_consumer_session 方法测试"""

    def test_bind_session_success(self, cli_worker):
        """成功绑定 session"""
        mock_session = MagicMock()
        mock_session.session_id = "gateway_session_123"

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_session

        mock_db_ctx = MagicMock()
        mock_db_ctx.__enter__ = Mock(return_value=mock_db)
        mock_db_ctx.__exit__ = Mock(return_value=False)

        with patch(
            "src.processors.claude_code.cli_worker.get_db_session",
            return_value=mock_db_ctx,
        ):
            cli_worker._bind_consumer_session(
                "astra", "chat_xyz", "new_consumer_session"
            )

        assert mock_session.consumer_session_id == "new_consumer_session"
        mock_db.commit.assert_called_once()

    def test_bind_session_no_existing_gateway_session(self, cli_worker):
        """无对应 GatewaySession"""
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        mock_db_ctx = MagicMock()
        mock_db_ctx.__enter__ = Mock(return_value=mock_db)
        mock_db_ctx.__exit__ = Mock(return_value=False)

        with patch(
            "src.processors.claude_code.cli_worker.get_db_session",
            return_value=mock_db_ctx,
        ):
            cli_worker._bind_consumer_session("astra", "chat_xyz", "new_session")

        mock_db.commit.assert_not_called()

    def test_bind_session_missing_params(self, cli_worker):
        """缺少必要参数不执行"""
        with patch("src.processors.claude_code.cli_worker.get_db_session"):
            cli_worker._bind_consumer_session("", "chat", "session")
            cli_worker._bind_consumer_session("bot", "", "session")
            cli_worker._bind_consumer_session("bot", "chat", "")


# ---------------------------------------------------------------------------
# CLIResult dataclass 测试
# ---------------------------------------------------------------------------


class TestCLIResult:
    """CLIResult 数据类测试"""

    def test_cli_result_success_fields(self):
        """成功结果字段"""
        result = CLIResult(
            success=True, output="Response text", session_id="session_123", error=None
        )
        assert result.success is True
        assert result.output == "Response text"
        assert result.session_id == "session_123"
        assert result.error is None

    def test_cli_result_failure_fields(self):
        """失败结果字段"""
        result = CLIResult(
            success=False, output=None, session_id=None, error="API timeout"
        )
        assert result.success is False
        assert result.output is None
        assert result.session_id is None
        assert result.error == "API timeout"

    def test_cli_result_frozen(self):
        """CLIResult 是 frozen=True 的 dataclass"""
        result = CLIResult(success=True)
        with pytest.raises(Exception):  # FrozenInstanceError
            result.success = False
