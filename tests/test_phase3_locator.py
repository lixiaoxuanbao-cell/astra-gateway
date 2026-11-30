"""
阶段3：ClaudeWindowLocator 会话管理功能测试

测试范围：
1. open_new_terminal() - 打开新终端
2. build_new_session_command() - 构建新会话命令
3. build_resume_command() - 构建恢复会话命令
4. wait_for_claude_start() - 等待启动
5. _start_new_session() - 新会话流程
6. _resume_session() - 恢复会话流程
7. select_new_session_strategy() - 策略选择
8. find_window() - 统一流程入口

v3.0 API 变更：
- find_window(session: Optional[GatewaySession] = None)
- _resume_session(session: GatewaySession)
- select_new_session_strategy(session: Optional[GatewaySession] = None)
- 不再使用标题匹配，使用 resume/new 策略
"""

import shlex
from unittest.mock import Mock, patch

import pytest

from src.processors.claude_code.locator import ClaudeWindowLocator


class TestClaudeWindowLocatorPhase3:
    """ClaudeWindowLocator 阶段3功能测试"""

    @pytest.fixture
    def locator(self):
        """创建测试用的 ClaudeWindowLocator 实例"""
        return ClaudeWindowLocator()

    @pytest.fixture
    def mock_session(self):
        """创建 mock GatewaySession 对象"""
        session = Mock()
        session.session_id = "gw_sess_test123"
        session.bot_id = "astra"
        session.chat_id = "test_chat"
        session.consumer_id = "test_consumer"
        session.consumer_session_id = "claude_sess_456"
        session.pid = None
        session.process_name = "Claude Code"
        session.status = "active"
        return session

    @pytest.fixture
    def mock_session_with_pid(self):
        """创建带 PID 的 mock GatewaySession 对象"""
        session = Mock()
        session.session_id = "gw_sess_test456"
        session.bot_id = "astra"
        session.chat_id = "test_chat"
        session.consumer_id = "test_consumer"
        session.consumer_session_id = "claude_sess_789"
        session.pid = 1234
        session.process_name = "Claude Code"
        session.status = "active"
        return session

    @pytest.fixture
    def mock_session_no_consumer_session(self):
        """创建没有 consumer_session_id 的 mock GatewaySession 对象"""
        session = Mock()
        session.session_id = "gw_sess_test789"
        session.bot_id = "astra"
        session.chat_id = "test_chat"
        session.consumer_id = "test_consumer"
        session.consumer_session_id = None
        session.pid = None
        session.process_name = "Claude Code"
        session.status = "active"
        return session

    class TestOpenNewTerminal:
        """打开新终端测试"""

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_open_terminal_success(self, mock_run, locator):
            """成功打开 Terminal"""
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout.strip.return_value = "Terminal Window, ttys001"
            mock_run.return_value = mock_result

            result = locator.open_new_terminal("Terminal")
            assert result["success"] is True
            assert result["app"] == "Terminal"
            assert "tty" in result
            assert result["tty"] == "/dev/ttys001"

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_open_iterm2_success(self, mock_run, locator):
            """成功打开 iTerm2"""
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout.strip.return_value = "iTerm2 Window, ttys002"
            mock_run.return_value = mock_result

            result = locator.open_new_terminal("iTerm2")
            assert result["success"] is True
            assert result["app"] == "iTerm2"
            assert result["tty"] == "/dev/ttys002"

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_open_failure(self, mock_run, locator):
            """打开终端失败"""
            mock_run.side_effect = Exception("Failed to open")

            result = locator.open_new_terminal("Terminal")
            assert result["success"] is False
            assert "reason" in result

    class TestBuildCommands:
        """命令构建测试"""

        @pytest.mark.parametrize(
            "checkout_name", ["astra-gateway", "gateway workspace"]
        )
        def test_build_new_session_command(
            self, locator, monkeypatch, tmp_path, checkout_name
        ):
            """构建新会话命令"""
            project_root = tmp_path / checkout_name
            monkeypatch.setattr(
                "src.processors.claude_code.locator.__file__",
                str(project_root / "src/processors/claude_code/locator.py"),
            )
            cmd = locator.build_new_session_command()
            assert cmd == (
                f"cd {shlex.quote(str(project_root))} && "
                "exec claude --dangerously-skip-permissions"
            )

        @pytest.mark.parametrize(
            "checkout_name", ["astra-gateway", "gateway workspace"]
        )
        def test_build_resume_command_valid(
            self, locator, monkeypatch, tmp_path, checkout_name
        ):
            """构建有效的 resume 命令"""
            project_root = tmp_path / checkout_name
            monkeypatch.setattr(
                "src.processors.claude_code.locator.__file__",
                str(project_root / "src/processors/claude_code/locator.py"),
            )
            cmd = locator.build_resume_command("test_session_123")
            assert cmd == (
                f"cd {shlex.quote(str(project_root))} && "
                "exec claude --resume test_session_123 "
                "--dangerously-skip-permissions"
            )

        def test_build_resume_command_invalid(self, locator):
            """构建无效的 resume 命令（长度太短）"""
            with pytest.raises(ValueError):
                locator.build_resume_command("short")

        def test_build_resume_command_invalid_chars(self, locator):
            """构建无效的 resume 命令（包含特殊字符）"""
            with pytest.raises(ValueError):
                locator.build_resume_command("invalid!session")

    class TestSessionStrategy:
        """会话策略选择测试 (v3.0 API)"""

        def test_strategy_resume_with_session(self, locator, mock_session):
            """有 consumer_session_id 的 session 且本地存在时返回 resume 策略"""
            # Mock the _check_session_exists method to return True
            with patch.object(locator, "_check_session_exists", return_value=True):
                strategy = locator.select_new_session_strategy(mock_session)
                assert strategy == "resume"

        def test_strategy_new_without_session(self, locator):
            """无 session 时返回 new 策略"""
            strategy = locator.select_new_session_strategy(None)
            assert strategy == "new"

        def test_strategy_new_session_no_consumer_session_id(
            self, locator, mock_session_no_consumer_session
        ):
            """session 存在但没有 consumer_session_id 时返回 new 策略"""
            strategy = locator.select_new_session_strategy(
                mock_session_no_consumer_session
            )
            assert strategy == "new"

    class TestFindWindowFlow:
        """统一流程入口测试 (v3.0 API)"""

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_pid_success(
            self, mock_new, mock_resume, mock_pid, locator, mock_session_with_pid
        ):
            """PID 定位成功"""
            mock_pid.return_value = {"found": True, "window": "Test Window"}

            result = locator.find_window(session=mock_session_with_pid)
            assert result["found"] is True
            assert result["method"] == "pid"
            mock_resume.assert_not_called()
            mock_new.assert_not_called()

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        @patch.object(ClaudeWindowLocator, "_check_session_exists")
        def test_find_window_resume_success(
            self,
            mock_check,
            mock_new,
            mock_resume,
            mock_pid,
            locator,
            mock_session_with_pid,
        ):
            """有 pid 但 PID 失败，有 consumer_session_id 且本地存在，resume 成功"""
            # mock_session_with_pid 有 pid，所以会尝试 _find_by_pid
            # PID 失败后，因为有 consumer_session_id 且本地存在，所以尝试 resume
            mock_pid.return_value = {"found": False, "reason": "pid_invalid"}
            mock_check.return_value = True  # Session exists locally
            mock_resume.return_value = {
                "found": True,
                "method": "resume",
                "window": "Resumed Window",
            }

            result = locator.find_window(session=mock_session_with_pid)
            assert result["found"] is True
            assert result["method"] == "resume"
            mock_resume.assert_called_once()
            mock_new.assert_not_called()

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_resume_fallback_new(
            self, mock_new, mock_resume, mock_pid, locator, mock_session
        ):
            """PID 失败，resume 失败，fallback 到 new"""
            mock_pid.return_value = {"found": False, "reason": "pid_invalid"}
            mock_resume.return_value = {"found": False, "reason": "resume_failed"}
            mock_new.return_value = {
                "found": True,
                "method": "new",
                "window": "New Window",
            }

            result = locator.find_window(session=mock_session)
            assert result["found"] is True
            assert result["method"] == "new"
            mock_new.assert_called_once()

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_all_fail(
            self, mock_new, mock_resume, mock_pid, locator, mock_session
        ):
            """所有方法都失败"""
            mock_pid.return_value = {"found": False, "reason": "pid_invalid"}
            mock_resume.return_value = {"found": False, "reason": "resume_failed"}
            mock_new.return_value = {"found": False, "reason": "new_failed"}

            result = locator.find_window(session=mock_session)
            assert result["found"] is False

        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_no_session(self, mock_new, locator):
            """不提供 session 对象"""
            mock_new.return_value = {
                "found": True,
                "method": "new",
                "window": "New Window",
            }

            result = locator.find_window(session=None)
            assert result["found"] is True
            assert result["method"] == "new"

    class TestStartNewSession:
        """新会话流程测试"""

        @patch.object(ClaudeWindowLocator, "open_new_terminal")
        @patch.object(ClaudeWindowLocator, "wait_for_claude_start")
        def test_start_new_session_success(self, mock_wait, mock_open, locator):
            """新会话启动成功"""
            mock_open.return_value = {
                "success": True,
                "app": "Terminal",
                "window": "New Window",
                "tty": "/dev/ttys001",
            }
            mock_wait.return_value = (1234, "new_session_abc123")

            result = locator._start_new_session()
            assert result["found"] is True
            assert result["method"] == "new"
            assert result["pid"] == 1234
            assert result["session_id"] == "new_session_abc123"
            mock_open.assert_called_once_with(
                "Terminal", locator.build_new_session_command()
            )

        @patch.object(ClaudeWindowLocator, "open_new_terminal")
        def test_start_new_session_terminal_failure(self, mock_open, locator):
            """终端打开失败"""
            mock_open.return_value = {"success": False, "reason": "terminal_failed"}

            result = locator._start_new_session()
            assert result["found"] is False
            assert result["method"] == "new"

        @patch.object(ClaudeWindowLocator, "open_new_terminal")
        @patch.object(ClaudeWindowLocator, "wait_for_claude_start")
        def test_start_new_session_timeout(self, mock_wait, mock_open, locator):
            """终端命令已执行，但 Claude 启动超时"""
            mock_open.return_value = {
                "success": True,
                "app": "Terminal",
                "window": "New Window",
                "tty": "/dev/ttys001",
            }
            mock_wait.return_value = None

            result = locator._start_new_session()
            assert result["found"] is False
            assert result["method"] == "new"

    class TestResumeSession:
        """恢复会话流程测试 (v3.0 API)"""

        @patch.object(ClaudeWindowLocator, "open_new_terminal")
        @patch.object(ClaudeWindowLocator, "wait_for_claude_start")
        @patch.object(ClaudeWindowLocator, "_check_session_exists")
        def test_resume_session_success(
            self, mock_check, mock_wait, mock_open, locator, mock_session
        ):
            """会话恢复成功（session 本地存在）"""
            mock_check.return_value = True  # Session exists locally
            mock_open.return_value = {
                "success": True,
                "app": "Terminal",
                "window": "Resume Window",
                "tty": "/dev/ttys002",
            }
            mock_wait.return_value = (5678, "resumed_session_xyz456")

            result = locator._resume_session(mock_session)
            assert result["found"] is True
            assert result["method"] == "resume"
            assert result["pid"] == 5678
            assert result["session_id"] == "resumed_session_xyz456"
            mock_open.assert_called_once_with(
                "Terminal", locator.build_resume_command("claude_sess_456")
            )

        @patch.object(ClaudeWindowLocator, "open_new_terminal")
        def test_resume_session_terminal_failure(
            self, mock_open, locator, mock_session
        ):
            """终端打开失败"""
            mock_open.return_value = {"success": False, "reason": "terminal_failed"}

            result = locator._resume_session(mock_session)
            assert result["found"] is False
            assert result["method"] == "resume"

        @patch.object(ClaudeWindowLocator, "open_new_terminal")
        @patch.object(ClaudeWindowLocator, "wait_for_claude_start")
        @patch.object(ClaudeWindowLocator, "_check_session_exists", return_value=True)
        def test_resume_session_timeout(
            self, mock_check, mock_wait, mock_open, locator, mock_session
        ):
            """resume 命令已执行，但 Claude 启动超时"""
            mock_open.return_value = {
                "success": True,
                "app": "Terminal",
                "window": "Resume Window",
                "tty": "/dev/ttys002",
            }
            mock_wait.return_value = None

            result = locator._resume_session(mock_session)
            assert result["found"] is False
            assert result["method"] == "resume"

    class TestWaitForClaudeStart:
        """等待 Claude 启动测试"""

        @patch("time.sleep")
        @patch("src.processors.claude_code.locator.subprocess.run")
        @patch.object(ClaudeWindowLocator, "_read_session_id")
        def test_wait_for_claude_start_success(
            self, mock_read, mock_run, mock_sleep, locator
        ):
            """成功等待到 Claude 启动"""
            # 第一次 lsof 调用返回 PID
            lsof_result = Mock()
            lsof_result.stdout = "1234\n"
            lsof_result.returncode = 0

            # 第二次 ps 调用返回命令行
            ps_result = Mock()
            ps_result.stdout = "/usr/local/bin/claude"
            ps_result.returncode = 0

            mock_run.side_effect = [lsof_result, ps_result]
            mock_read.return_value = "test_session"

            result = locator.wait_for_claude_start("/dev/ttys001", timeout_seconds=1)
            assert result is not None
            assert len(result) == 2
            assert result[0] == 1234
            assert result[1] == "test_session"

        def test_wait_for_claude_start_invalid_tty(self, locator):
            """无效的 TTY 路径"""
            result = locator.wait_for_claude_start("invalid_tty", timeout_seconds=1)
            assert result is None

    class TestFindWindowCompat:
        """兼容性接口测试 (向后兼容旧 API)"""

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_compat_with_pid(self, mock_new, mock_pid, locator):
            """兼容接口：使用 pid 参数"""
            mock_pid.return_value = {"found": True, "window": "Test Window"}

            result = locator.find_window_compat(pid=1234)
            assert result["found"] is True
            assert result["method"] == "pid"

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_compat_with_session_id(
            self, mock_new, mock_resume, mock_pid, locator
        ):
            """兼容接口：使用 session_id 参数"""
            mock_pid.return_value = {"found": False, "reason": "pid_invalid"}
            mock_resume.return_value = {"found": False, "reason": "resume_failed"}
            mock_new.return_value = {
                "found": True,
                "method": "new",
                "window": "New Window",
            }

            result = locator.find_window_compat(session_id="test_session")
            assert result["found"] is True
            assert result["method"] == "new"

    class TestTTYWindowFinding:
        """TTY 窗口查找功能测试"""

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_find_terminal_window_by_tty_success(self, mock_run, locator):
            """通过 TTY 找到 Terminal 窗口"""
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout.strip.return_value = "Terminal - ttys001"
            mock_run.return_value = mock_result

            result = locator._find_terminal_window_by_tty("/dev/ttys001")
            assert result["found"] is True
            assert result["app"] == "Terminal"
            assert result["tty"] == "/dev/ttys001"

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_find_terminal_window_by_tty_failure(self, mock_run, locator):
            """通过 TTY 找不到 Terminal 窗口"""
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout.strip.return_value = ""
            mock_run.return_value = mock_result

            result = locator._find_terminal_window_by_tty("/dev/ttys999")
            assert result["found"] is False
            assert "reason" in result

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_find_iterm_window_by_tty_success(self, mock_run, locator):
            """通过 TTY 找到 iTerm2 窗口"""
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout.strip.return_value = "iTerm2 - ttys002"
            mock_run.return_value = mock_result

            result = locator._find_iterm_window_by_tty("/dev/ttys002")
            assert result["found"] is True
            assert result["app"] == "iTerm2"
            assert result["tty"] == "/dev/ttys002"

        @patch("src.processors.claude_code.locator.subprocess.run")
        def test_find_iterm_window_by_tty_failure(self, mock_run, locator):
            """通过 TTY 找不到 iTerm2 窗口"""
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout.strip.return_value = ""
            mock_run.return_value = mock_result

            result = locator._find_iterm_window_by_tty("/dev/ttys999")
            assert result["found"] is False
            assert "reason" in result

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        @patch.object(ClaudeWindowLocator, "_get_tty_by_pid")
        @patch.object(ClaudeWindowLocator, "_find_terminal_window_by_tty")
        def test_find_by_pid_terminal_success(
            self, mock_terminal, mock_tty, mock_pid_valid, locator
        ):
            """通过 PID 找到 Terminal 窗口"""
            mock_pid_valid.return_value = True
            mock_tty.return_value = "/dev/ttys001"
            mock_terminal.return_value = {
                "found": True,
                "app": "Terminal",
                "window": "Terminal - ttys001",
                "tty": "/dev/ttys001",
            }

            result = locator._find_by_pid(1234)
            assert result["found"] is True
            assert result["method"] == "pid"

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        @patch.object(ClaudeWindowLocator, "_get_tty_by_pid")
        @patch.object(ClaudeWindowLocator, "_find_terminal_window_by_tty")
        @patch.object(ClaudeWindowLocator, "_find_iterm_window_by_tty")
        def test_find_by_pid_iterm_success(
            self, mock_iterm, mock_terminal, mock_tty, mock_pid_valid, locator
        ):
            """通过 PID 找到 iTerm2 窗口（Terminal 失败后回退）"""
            mock_pid_valid.return_value = True
            mock_tty.return_value = "/dev/ttys002"
            mock_terminal.return_value = {
                "found": False,
                "reason": "terminal_window_not_found",
            }
            mock_iterm.return_value = {
                "found": True,
                "app": "iTerm2",
                "window": "iTerm2 - ttys002",
                "tty": "/dev/ttys002",
            }

            result = locator._find_by_pid(1234)
            assert result["found"] is True
            assert result["method"] == "pid"

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        @patch.object(ClaudeWindowLocator, "_get_tty_by_pid")
        @patch.object(ClaudeWindowLocator, "_find_terminal_window_by_tty")
        @patch.object(ClaudeWindowLocator, "_find_iterm_window_by_tty")
        def test_find_by_pid_all_failed(
            self, mock_iterm, mock_terminal, mock_tty, mock_pid_valid, locator
        ):
            """通过 PID 找不到窗口（所有方法都失败）"""
            mock_pid_valid.return_value = True
            mock_tty.return_value = "/dev/ttys999"
            mock_terminal.return_value = {
                "found": False,
                "reason": "terminal_window_not_found",
            }
            mock_iterm.return_value = {
                "found": False,
                "reason": "iterm_window_not_found",
            }

            result = locator._find_by_pid(1234)
            assert result["found"] is False
            assert result["reason"] == "tty_window_not_found"

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        def test_find_by_pid_invalid(self, mock_pid_valid, locator):
            """PID 无效"""
            mock_pid_valid.return_value = False

            result = locator._find_by_pid(9999)
            assert result["found"] is False
            assert result["reason"] == "pid_invalid"

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        @patch.object(ClaudeWindowLocator, "_get_tty_by_pid")
        def test_find_by_pid_no_tty(self, mock_tty, mock_pid_valid, locator):
            """PID 有效但没有 TTY"""
            mock_pid_valid.return_value = True
            mock_tty.return_value = None

            result = locator._find_by_pid(1234)
            assert result["found"] is False
            assert result["reason"] == "tty_not_found"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
