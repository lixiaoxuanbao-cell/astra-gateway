"""
阶段2：ClaudeWindowLocator 验收测试

测试范围：
1. _is_pid_valid() - PID 有效性检查
2. _get_tty_by_pid() - 通过 PID 获取 TTY
3. _find_by_pid() - PID 定位窗口
4. _find_by_title() - 标题匹配备用方案（已废弃，保留测试）
5. find_window() - 统一查找入口

v3.0 API 变更：
- find_window(session: Optional[GatewaySession] = None)
- 不再使用标题匹配，使用 resume/new 策略
"""

from unittest.mock import MagicMock, Mock, patch

import pytest

from src.processors.claude_code.locator import ClaudeWindowLocator


class TestClaudeWindowLocator:
    """ClaudeWindowLocator 功能测试"""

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
        session.pid = 1234
        session.process_name = "Claude Code"
        session.status = "active"
        return session

    class TestIsPidValid:
        """PID 有效性检查测试"""

        @patch("os.kill")
        def test_pid_valid(self, mock_kill, locator):
            """测试有效的 PID"""
            mock_kill.return_value = None
            assert locator._is_pid_valid(1234) is True

        @patch("os.kill")
        def test_pid_invalid(self, mock_kill, locator):
            """测试无效的 PID"""
            mock_kill.side_effect = OSError("No such process")
            assert locator._is_pid_valid(99999) is False

    class TestGetTtyByPid:
        """通过 PID 获取 TTY 测试"""

        @patch("subprocess.run")
        def test_get_tty_success(self, mock_run, locator):
            """成功获取 TTY"""
            mock_result = MagicMock()
            mock_result.stdout.strip.return_value = "ttys001"
            mock_run.return_value = Mock(
                stdout=MagicMock(strip=lambda: "ttys001"), returncode=0
            )

            tty = locator._get_tty_by_pid(1234)
            assert tty == "/dev/ttys001"

        @patch("subprocess.run")
        def test_get_tty_no_output(self, mock_run, locator):
            """无 TTY 输出"""
            mock_run.return_value = Mock(
                stdout=MagicMock(strip=lambda: ""), returncode=0
            )

            tty = locator._get_tty_by_pid(1234)
            assert tty is None

        @patch("subprocess.run")
        def test_get_tty_error(self, mock_run, locator):
            """获取 TTY 时出错"""
            mock_run.side_effect = Exception("Command failed")

            tty = locator._get_tty_by_pid(1234)
            assert tty is None

    class TestFindByPid:
        """通过 PID 查找窗口测试"""

        @patch.object(ClaudeWindowLocator, "_find_iterm_window_by_tty")
        @patch.object(ClaudeWindowLocator, "_find_terminal_window_by_tty")
        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        @patch.object(ClaudeWindowLocator, "_get_tty_by_pid")
        def test_find_by_pid_valid(
            self,
            mock_get_tty,
            mock_is_valid,
            mock_terminal,
            mock_iterm,
            locator,
        ):
            """有效 PID 但 TTY 未匹配到任何窗口"""
            mock_is_valid.return_value = True
            mock_get_tty.return_value = "/dev/ttys001"
            mock_terminal.return_value = {"found": False}
            mock_iterm.return_value = {"found": False}

            result = locator._find_by_pid(1234)
            assert result["found"] is False
            assert "tty_window_not_found" in result["reason"]

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        def test_find_by_pid_invalid(self, mock_is_valid, locator):
            """无效 PID"""
            mock_is_valid.return_value = False

            result = locator._find_by_pid(99999)
            assert result["found"] is False
            assert "pid_invalid" in result["reason"]

        @patch.object(ClaudeWindowLocator, "_is_pid_valid")
        @patch.object(ClaudeWindowLocator, "_get_tty_by_pid")
        def test_find_by_pid_no_tty(self, mock_get_tty, mock_is_valid, locator):
            """PID 有效但无 TTY"""
            mock_is_valid.return_value = True
            mock_get_tty.return_value = None

            result = locator._find_by_pid(1234)
            assert result["found"] is False
            assert "tty_not_found" in result["reason"]

    class TestFindByTitle:
        """标题匹配查找窗口测试（已废弃，保留用于历史记录）"""

        @patch("src.processors.claude_code.locator.find_claude_window")
        def test_find_by_title_success(self, mock_find, locator):
            """标题匹配成功"""
            mock_find.return_value = {"found": True, "output": "Terminal - Claude"}

            result = locator._find_by_title()
            assert result["found"] is True

        @patch("src.processors.claude_code.locator.find_claude_window")
        def test_find_by_title_failure(self, mock_find, locator):
            """标题匹配失败"""
            mock_find.return_value = {"found": False}

            result = locator._find_by_title()
            assert result["found"] is False

    class TestFindWindow:
        """统一查找入口测试 (v3.0 API)"""

        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_with_session_pid_success(
            self, mock_new, mock_resume, mock_pid, locator, mock_session
        ):
            """使用 session 对象，PID 定位成功"""
            mock_pid.return_value = {"found": True, "window": "Test Window"}

            result = locator.find_window(session=mock_session)
            assert result["found"] is True
            assert result["method"] == "pid"
            mock_pid.assert_called_once_with(1234)
            mock_resume.assert_not_called()
            mock_new.assert_not_called()

        @patch.object(ClaudeWindowLocator, "select_new_session_strategy")
        @patch.object(ClaudeWindowLocator, "_find_by_pid")
        @patch.object(ClaudeWindowLocator, "_resume_session")
        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_pid_fallback_resume(
            self,
            mock_new,
            mock_resume,
            mock_pid,
            mock_strategy,
            locator,
            mock_session,
        ):
            """PID 失败，strategy=resume（本地会话文件存在），resume 成功"""
            mock_pid.return_value = {"found": False, "reason": "pid_invalid"}
            mock_strategy.return_value = "resume"
            mock_resume.return_value = {
                "found": True,
                "method": "resume",
                "window": "Resumed Window",
            }

            result = locator.find_window(session=mock_session)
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
            assert result["method"] == "none"

        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_no_session(self, mock_new, locator):
            """不提供 session 对象，直接 new"""
            mock_new.return_value = {
                "found": True,
                "method": "new",
                "window": "New Window",
            }

            result = locator.find_window(session=None)
            assert result["found"] is True
            assert result["method"] == "new"
            mock_new.assert_called_once()

        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_session_no_pid(self, mock_new, locator, mock_session):
            """session 对象没有 PID，直接 new"""
            mock_session.pid = None
            mock_new.return_value = {
                "found": True,
                "method": "new",
                "window": "New Window",
            }

            result = locator.find_window(session=mock_session)
            assert result["found"] is True
            assert result["method"] == "new"
            mock_new.assert_called_once()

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

        @patch.object(ClaudeWindowLocator, "_start_new_session")
        def test_find_window_compat_no_params(self, mock_new, locator):
            """兼容接口：不提供任何参数"""
            mock_new.return_value = {
                "found": True,
                "method": "new",
                "window": "New Window",
            }

            result = locator.find_window_compat()
            assert result["found"] is True
            assert result["method"] == "new"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
