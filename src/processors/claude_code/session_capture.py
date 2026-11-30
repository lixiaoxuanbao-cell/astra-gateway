"""
Claude Code Session Capture

通过 TTY → PID → SessionID 映射获取当前活跃会话
"""

import json
import logging
import subprocess
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


class ClaudeSessionCapture:
    """Claude Code 会话捕获（基于 TTY 映射）"""

    CLAUDE_SESSIONS_DIR = Path.home() / ".claude" / "sessions"

    def capture_active_session(self) -> Optional[Tuple[str, int]]:
        """捕获当前活跃 Claude Code 窗口的 SessionID 和 PID

        Returns:
            (session_id, pid) 元组，失败返回 None
        """
        # Step 1: 获取窗口 TTY
        tty = self._get_terminal_tty()
        if not tty:
            logger.debug("Failed to get Terminal TTY")
            return None

        # Step 2: TTY → PID
        pid = self._get_claude_pid_by_tty(tty)
        if not pid:
            logger.debug(f"No Claude Code process found for TTY {tty}")
            return None

        # Step 3: PID → SessionID
        session_id = self._read_session_id(pid)
        if session_id:
            logger.info(f"Captured session {session_id} (TTY={tty}, PID={pid})")
            return (session_id, pid)
        else:
            logger.debug(f"No session file found for PID {pid}")
            return None

    def _get_terminal_tty(self) -> Optional[str]:
        """获取当前 Terminal 窗口的 TTY"""
        script = """
        tell application "Terminal"
            if (count of windows) > 0 then
                return tty of selected tab of window 1
            end if
        end tell
        """

        try:
            result = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=5
            )

            if result.returncode == 0 and result.stdout.strip():
                tty = result.stdout.strip()
                if not tty.startswith("/dev/"):
                    tty = f"/dev/{tty}"
                return tty

        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.debug(f"Failed to get Terminal TTY: {e}")

        # 尝试 iTerm2
        return self._get_iterm_tty()

    def _get_iterm_tty(self) -> Optional[str]:
        """获取当前 iTerm2 窗口的 TTY"""
        script = """
        tell application "iTerm2"
            if (count of windows) > 0 then
                tell current window
                    tell current session
                        return tty
                    end tell
                end tell
            end if
        end tell
        """

        try:
            result = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=5
            )

            if result.returncode == 0 and result.stdout.strip():
                tty = result.stdout.strip()
                if not tty.startswith("/dev/"):
                    tty = f"/dev/{tty}"
                return tty

        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.debug(f"Failed to get iTerm2 TTY: {e}")

        return None

    def _get_claude_pid_by_tty(self, tty: str) -> Optional[int]:
        """通过 TTY 查找 Claude Code 进程 PID"""
        try:
            result = subprocess.run(
                ["ps", "-t", tty, "-o", "pid,command="],
                capture_output=True,
                text=True,
                timeout=5,
            )

            for line in result.stdout.splitlines():
                if "claude" in line and "--dangerously-skip-permissions" in line:
                    parts = line.strip().split()
                    if parts:
                        return int(parts[0])

        except (subprocess.TimeoutExpired, ValueError, FileNotFoundError) as e:
            logger.debug(f"Failed to get PID by TTY {tty}: {e}")

        return None

    def _read_session_id(self, pid: int) -> Optional[str]:
        """读取 PID 对应的 SessionID"""
        session_file = self.CLAUDE_SESSIONS_DIR / f"{pid}.json"

        if not session_file.exists():
            return None

        try:
            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("sessionId")

        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to read session file {session_file}: {e}")
            return None
