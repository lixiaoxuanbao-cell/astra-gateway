"""
Unit tests for ClaudeCLIWorker async execution (T011)

Tests T011: CLI Worker 统一捕获方式
- execute_cli() 改为使用 subprocess.Popen 异步执行
- 不再等待 CLI 返回结果
- 回复由 ~/.claude/hooks/transcript_watcher.py 实时推送
"""

import uuid
from unittest import mock

import pytest

from src.models.gateway_session import GatewaySession
from src.processors.claude_code.cli_worker import (
    AsyncCLIContext,
    ClaudeCLIWorker,
)

# =============================================================================
# Test Fixtures
# =============================================================================


@pytest.fixture
def worker():
    """Build a CLI worker without acquiring a lock or resolving a live consumer."""
    with (
        mock.patch("src.processors.base_rpa.BaseRPABridge._acquire_singleton_lock"),
        mock.patch(
            "src.processors.base_rpa.BaseRPABridge._resolve_consumer_id",
            return_value="claude_code",
        ) as resolve_consumer,
    ):
        cli_worker = ClaudeCLIWorker()

    resolve_consumer.assert_called_once_with("claude_code", strict=True)
    return cli_worker


@pytest.fixture
def mock_gateway_session():
    """创建模拟的 GatewaySession"""
    return GatewaySession(
        session_id=str(uuid.uuid4()),
        bot_id="test_bot",
        chat_id="test_chat",
        consumer_id="claude_code",
        consumer_session_id=str(uuid.uuid4()),
        pid=12345,
        status="active",
    )


@pytest.fixture
def mock_jsonl_file(tmp_path):
    """创建模拟的 jsonl 文件"""
    session_id = str(uuid.uuid4())
    projects_dir = tmp_path / ".claude" / "projects"
    projects_dir.mkdir(parents=True)

    project_dir = projects_dir / "test_project"
    project_dir.mkdir()

    jsonl_path = project_dir / f"{session_id}.jsonl"
    jsonl_path.write_text(
        '{"type": "user", "message": {"content": [{"text": "test"}]}}\n'
    )

    return session_id, jsonl_path


# =============================================================================
# Test Cases
# =============================================================================


class TestExecuteCLIAsync:
    """测试 execute_cli_async 方法"""

    def test_execute_cli_async_success(self, worker):
        """测试成功异步启动 CLI 进程"""
        # Mock subprocess.Popen
        mock_process = mock.MagicMock()
        mock_process.pid = 12345

        with mock.patch("subprocess.Popen", return_value=mock_process):
            context = worker.execute_cli_async(
                text="Hello",
                message_id=str(uuid.uuid4()),
                bot_id="test_bot",
                chat_id="test_chat",
                csid=None,
            )

        assert context is not None
        assert context.process == mock_process
        assert context.session_id is None  # 新会话，没有 csid
        assert context.jsonl_path is None  # 没有 session_id，无法确定 jsonl 路径

    def test_execute_cli_async_with_resume(self, worker, mock_jsonl_file, tmp_path):
        """测试带 resume 的异步执行"""
        session_id, jsonl_path = mock_jsonl_file

        # Mock subprocess.Popen
        mock_process = mock.MagicMock()
        mock_process.pid = 12345

        with (
            mock.patch("subprocess.Popen", return_value=mock_process),
            mock.patch("pathlib.Path.home", return_value=tmp_path),
        ):
            context = worker.execute_cli_async(
                text="Hello",
                message_id=str(uuid.uuid4()),
                bot_id="test_bot",
                chat_id="test_chat",
                csid=session_id,
            )

        assert context is not None
        assert context.process == mock_process
        assert context.session_id == session_id
        assert context.jsonl_path == jsonl_path

    def test_execute_cli_async_failure(self, worker):
        """测试 CLI 启动失败"""
        # Mock subprocess.Popen 抛出异常
        with mock.patch("subprocess.Popen", side_effect=OSError("Command not found")):
            context = worker.execute_cli_async(
                text="Hello",
                message_id=str(uuid.uuid4()),
                bot_id="test_bot",
                chat_id="test_chat",
            )

        assert context is None


class TestGetJsonlOutputPath:
    """测试 _get_jsonl_output_path 方法"""

    def test_get_jsonl_output_path_success(self, worker, tmp_path):
        """测试成功找到 jsonl 文件"""
        session_id = str(uuid.uuid4())
        projects_dir = tmp_path / ".claude" / "projects"
        projects_dir.mkdir(parents=True)

        project_dir = projects_dir / "test_project"
        project_dir.mkdir()

        jsonl_path = project_dir / f"{session_id}.jsonl"
        jsonl_path.write_text("test")

        with mock.patch("pathlib.Path.home", return_value=tmp_path):
            found_path = worker._get_jsonl_output_path(session_id)

        assert found_path is not None
        assert found_path == jsonl_path

    def test_get_jsonl_output_path_not_found(self, worker, tmp_path):
        """测试 jsonl 文件不存在"""
        session_id = str(uuid.uuid4())
        projects_dir = tmp_path / ".claude" / "projects"
        projects_dir.mkdir(parents=True)

        with mock.patch("pathlib.Path.home", return_value=tmp_path):
            found_path = worker._get_jsonl_output_path(session_id)

        assert found_path is None

    def test_get_jsonl_output_path_projects_dir_not_exist(self, worker, tmp_path):
        """测试 projects 目录不存在"""
        with mock.patch("pathlib.Path.home", return_value=tmp_path):
            found_path = worker._get_jsonl_output_path(str(uuid.uuid4()))

        assert found_path is None


class TestProcessMessageAsync:
    """测试 process_message 的异步执行流程"""

    def test_process_message_with_resume(self, worker, mock_gateway_session):
        """测试带 resume 的消息处理"""
        # Mock _get_gateway_session
        worker._get_gateway_session = mock.MagicMock(return_value=mock_gateway_session)

        # Mock execute_cli_async
        mock_process = mock.MagicMock()
        mock_context = AsyncCLIContext(
            process=mock_process,
            session_id=mock_gateway_session.consumer_session_id,
            jsonl_path=None,
            message_id=str(uuid.uuid4()),
            bot_id="test_bot",
            chat_id="test_chat",
        )
        worker.execute_cli_async = mock.MagicMock(return_value=mock_context)

        # Mock mark_as_processed
        worker.mark_as_processed = mock.MagicMock()

        # 处理消息
        message = {
            "message_id": str(uuid.uuid4()),
            "text": "Hello",
            "bot_id": "test_bot",
            "chat_id": "test_chat",
        }

        result = worker.process_message(message)

        # 验证处理成功
        assert result is True

        # 验证调用了异步执行
        worker.execute_cli_async.assert_called_once()

        # 验证标记了消息为已处理
        worker.mark_as_processed.assert_called_once()

    def test_process_message_new_session(self, worker, mock_gateway_session):
        """测试新会话的消息处理"""
        # Mock _get_gateway_session 返回没有 consumer_session_id 的会话
        mock_gateway_session.consumer_session_id = None
        worker._get_gateway_session = mock.MagicMock(return_value=mock_gateway_session)

        # Mock execute_cli_async
        mock_process = mock.MagicMock()
        mock_context = AsyncCLIContext(
            process=mock_process,
            session_id=None,  # 新会话，没有 session_id
            jsonl_path=None,
            message_id=str(uuid.uuid4()),
            bot_id="test_bot",
            chat_id="test_chat",
        )
        worker.execute_cli_async = mock.MagicMock(return_value=mock_context)

        # Mock mark_as_processed
        worker.mark_as_processed = mock.MagicMock()

        # 处理消息
        message = {
            "message_id": str(uuid.uuid4()),
            "text": "Hello",
            "bot_id": "test_bot",
            "chat_id": "test_chat",
        }

        result = worker.process_message(message)

        # 验证处理成功
        assert result is True

        # 验证调用了异步执行
        worker.execute_cli_async.assert_called_once()

        # 验证标记了消息为已处理
        worker.mark_as_processed.assert_called_once()

    def test_process_message_cli_start_failure(self, worker, mock_gateway_session):
        """测试 CLI 启动失败"""
        # Mock _get_gateway_session
        worker._get_gateway_session = mock.MagicMock(return_value=mock_gateway_session)

        # Mock execute_cli_async 返回 None（启动失败）
        worker.execute_cli_async = mock.MagicMock(return_value=None)

        # Mock _push_error
        worker._push_error = mock.MagicMock()

        # Mock mark_as_processed
        worker.mark_as_processed = mock.MagicMock()

        # 处理消息
        message = {
            "message_id": str(uuid.uuid4()),
            "text": "Hello",
            "bot_id": "test_bot",
            "chat_id": "test_chat",
        }

        result = worker.process_message(message)

        # 验证处理成功（即使 CLI 失败）
        assert result is True

        # 验证推送了错误通知
        worker._push_error.assert_called_once()

        # 验证标记了消息为已处理
        worker.mark_as_processed.assert_called_once()

    def test_process_message_empty_text(self, worker, mock_gateway_session):
        """测试空文本消息"""
        # Mock mark_as_processed
        worker.mark_as_processed = mock.MagicMock()

        # 处理空消息
        message = {
            "message_id": str(uuid.uuid4()),
            "text": "   ",  # 只有空格
            "bot_id": "test_bot",
            "chat_id": "test_chat",
        }

        result = worker.process_message(message)

        # 验证处理成功
        assert result is True

        # 验证标记了消息为已处理
        worker.mark_as_processed.assert_called_once()


class TestBackwardCompatibility:
    """测试向后兼容性"""

    def test_execute_cli_sync_still_works(self, worker):
        """测试同步版本的 execute_cli 仍然可用"""
        # Mock subprocess.run
        mock_result = mock.MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = '{"result": "test output", "session_id": "session123"}'

        with mock.patch("subprocess.run", return_value=mock_result):
            result = worker.execute_cli("Hello", csid=None, timeout=60)

        assert result.success is True
        assert result.output == "test output"
        assert result.session_id == "session123"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
