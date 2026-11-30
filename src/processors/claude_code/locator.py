#!/usr/bin/env python3
"""
Claude Code 终端定位器
使用 AppleScript 定位并控制 Claude Code 终端窗口
"""

import logging
import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("claude_locator")


class ClaudeWindowLocator:
    """Claude Code 窗口定位器（统一入口）"""

    def __init__(self):
        """初始化窗口定位器"""
        try:
            from src.processors.claude_code.session_capture import ClaudeSessionCapture

            self.capture = ClaudeSessionCapture()
        except Exception as e:
            logger.warning(f"Failed to initialize ClaudeSessionCapture: {e}")
            self.capture = None

    def _is_pid_valid(self, pid: int) -> bool:
        """检查 PID 是否仍然有效（进程存在）"""
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _check_session_exists(self, csid: str) -> bool:
        """检查本地是否存在对应的 jsonl 文件

        Args:
            csid: consumer_session_id

        Returns:
            True 如果文件存在，否则 False
        """
        projects_dir = Path.home() / ".claude" / "projects"
        exists = projects_dir.exists() and any(projects_dir.glob(f"**/{csid}.jsonl"))
        logger.info(f"CSID check: {csid} -> {'EXISTS' if exists else 'NOT FOUND'}")
        return exists

    def _get_tty_by_pid(self, pid: int) -> Optional[str]:
        """通过 PID 获取对应的 TTY 设备"""
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "tty="],
                capture_output=True,
                text=True,
                timeout=5,
            )
            tty = result.stdout.strip()
            if tty and tty != "?":
                return f"/dev/{tty}" if not tty.startswith("/dev/") else tty
            return None
        except Exception as e:
            logger.error(f"Failed to get TTY by PID {pid}: {e}")
            return None

    def _find_by_pid(self, pid: int) -> Dict[str, Any]:
        """通过 PID 查找窗口"""
        logger.info(f"Looking for window with PID {pid}")

        # 1. 检查 PID 有效性
        if not self._is_pid_valid(pid):
            logger.warning(f"PID {pid} is not valid")
            return {"found": False, "reason": "pid_invalid"}

        # 2. 获取 TTY
        tty = self._get_tty_by_pid(pid)
        if not tty:
            logger.warning(f"PID {pid} has no valid TTY")
            return {"found": False, "reason": "tty_not_found"}

        # 3. 读取 session_id（用于传递给调用方）
        session_id = self._read_session_id(pid)

        # 4. 通过 TTY 查找窗口
        # 首先尝试查找 Terminal 窗口
        terminal_result = self._find_terminal_window_by_tty(tty)
        if terminal_result["found"]:
            terminal_result["method"] = "pid"
            terminal_result["pid"] = pid
            terminal_result["session_id"] = session_id
            logger.info(f"PID {pid} matched Terminal window (tty={tty})")
            return terminal_result

        # 然后尝试查找 iTerm2 窗口
        iterm_result = self._find_iterm_window_by_tty(tty)
        if iterm_result["found"]:
            iterm_result["method"] = "pid"
            iterm_result["pid"] = pid
            iterm_result["session_id"] = session_id
            logger.info(f"PID {pid} matched iTerm2 window (tty={tty})")
            return iterm_result

        logger.warning(f"TTY-based window finding failed for PID {pid}: {tty}")
        return {"found": False, "reason": "tty_window_not_found"}

    def _find_terminal_window_by_tty(self, tty: str) -> Dict[str, Any]:
        """通过 TTY 查找 Terminal 窗口"""
        script = f"""
        tell application "Terminal"
            repeat with w in windows
                repeat with t in tabs of w
                    if tty of t is "{tty}" then
                        return {{app:"Terminal", window:name of w, tty:"{tty}", pid:missing value, session_id:missing value}}
                    end if
                end repeat
            end repeat
        end tell
        return {{}}
        """

        try:
            result = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=5
            )

            if result.returncode == 0 and result.stdout.strip():
                logger.info(f"Found Terminal window for TTY {tty}")
                return {
                    "found": True,
                    "app": "Terminal",
                    "window": result.stdout.strip(),
                    "tty": tty,
                    "pid": None,
                    "session_id": None,
                }

        except Exception as e:
            logger.debug(f"Failed to find Terminal window by TTY {tty}: {e}")

        return {"found": False, "reason": "terminal_window_not_found"}

    def _find_iterm_window_by_tty(self, tty: str) -> Dict[str, Any]:
        """通过 TTY 查找 iTerm2 窗口"""
        script = f"""
        tell application "iTerm2"
            repeat with w in windows
                repeat with p in tabs of w
                    repeat with s in sessions of p
                        if tty of s is "{tty}" then
                            return {{app:"iTerm2", window:name of w, tty:"{tty}", pid:missing value, session_id:missing value}}
                        end if
                    end repeat
                end repeat
            end repeat
        end tell
        return {{}}
        """

        try:
            result = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=5
            )

            if result.returncode == 0 and result.stdout.strip():
                logger.info(f"Found iTerm2 window for TTY {tty}")
                return {
                    "found": True,
                    "app": "iTerm2",
                    "window": result.stdout.strip(),
                    "tty": tty,
                    "pid": None,
                    "session_id": None,
                }

        except Exception as e:
            logger.debug(f"Failed to find iTerm2 window by TTY {tty}: {e}")

        return {"found": False, "reason": "iterm_window_not_found"}

    def _find_by_title(self) -> Dict[str, Any]:
        """通过标题匹配查找窗口（备用方案，保留用于回滚）"""
        logger.info("Trying to find window by title")
        return find_claude_window()

    def open_new_terminal(
        self, app: str = "Terminal", command: str = ""
    ) -> Dict[str, Any]:
        """
        打开新的终端窗口（支持 Terminal 和 iTerm2）

        Args:
            app: 终端应用名称 ("Terminal" 或 "iTerm2")

        Returns:
            {'success': bool, 'app': str, 'window': str, 'tty': str, 'reason': str}
        """
        logger.info(f"Opening new terminal: {app}")

        if app == "Terminal":
            script = """
            on run argv
                set commandText to item 1 of argv
                tell application "Terminal"
                    set newTab to do script commandText
                    activate
                    delay 0.5
                    set winName to name of front window
                    set ttyName to tty of newTab
                    return {winName, ttyName}
                end tell
            end run
            """
        else:  # iTerm2
            script = """
            on run argv
                set commandText to item 1 of argv
                tell application "iTerm2"
                    create window with default profile
                    if commandText is not "" then
                        tell current session of current window to write text commandText
                    end if
                    activate
                    delay 0.5
                    tell current session of current window
                        set ttyName to tty
                    end tell
                    set winName to name of current window
                    return {winName, ttyName}
                end tell
            end run
            """

        try:
            result = subprocess.run(
                ["osascript", "-e", script, "--", command],
                capture_output=True,
                text=True,
                timeout=10,
            )

            if result.returncode == 0:
                lines = result.stdout.strip().split(", ")
                if len(lines) >= 2:
                    win_name, tty_name = lines[0], lines[1]
                    tty = (
                        f"/dev/{tty_name}"
                        if not tty_name.startswith("/dev/")
                        else tty_name
                    )
                    return {"success": True, "app": app, "window": win_name, "tty": tty}
            return {"success": False, "reason": "terminal_open_failed"}

        except Exception as e:
            logger.error(f"Error opening new terminal: {e}")
            return {"success": False, "reason": str(e)}

    def build_new_session_command(self) -> str:
        """构建新会话命令"""
        project_root = Path(__file__).resolve().parents[3]
        return (
            f"cd {shlex.quote(str(project_root))} && "
            "exec claude --dangerously-skip-permissions"
        )

    def build_resume_command(self, session_id: str) -> str:
        """构建恢复会话命令"""
        # 简单验证 session_id 格式
        if not session_id or len(session_id) < 8 or len(session_id) > 64:
            raise ValueError("Invalid session_id format")
        # 只允许字母、数字、连字符和下划线
        if not all(c.isalnum() or c in "-_" for c in session_id):
            raise ValueError("Invalid characters in session_id")
        project_root = Path(__file__).resolve().parents[3]
        return (
            f"cd {shlex.quote(str(project_root))} && "
            f"exec claude --resume {session_id} --dangerously-skip-permissions"
        )

    def _read_session_id(self, pid: int) -> Optional[str]:
        """从进程读取 session_id（内部方法）"""
        try:
            # 尝试通过 ClaudeSessionCapture 读取
            if self.capture:
                try:
                    return self.capture._read_session_id(pid)
                except Exception as e:
                    logger.warning(f"Failed to read session_id from capture: {e}")
            # 从命令行参数读取
            cmd_result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                capture_output=True,
                text=True,
                timeout=2,
            )
            cmdline = cmd_result.stdout.strip()
            if "--resume" in cmdline:
                parts = cmdline.split()
                if "--resume" in parts:
                    idx = parts.index("--resume")
                    if idx + 1 < len(parts):
                        return parts[idx + 1]

            # 新版 Claude Code 不一定创建 ~/.claude/sessions/<pid>.json，
            # 但处理首条消息后通常会打开对应的 JSONL。通过 lsof 可可靠
            # 取得文件名中的 session ID。
            lsof_result = subprocess.run(
                ["lsof", "-p", str(pid), "-Fn"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            for line in lsof_result.stdout.splitlines():
                if line.startswith("n") and line.endswith(".jsonl"):
                    return Path(line[1:]).stem
            return None
        except Exception as e:
            logger.debug(f"Failed to read session_id: {e}")
            return None

    def wait_for_claude_start(
        self, tty: str, timeout_seconds: int = 30
    ) -> Optional[Tuple[int, Optional[str]]]:
        """
        等待 Claude Code 在指定 TTY 上启动

        Args:
            tty: TTY 设备路径
            timeout_seconds: 超时时间（秒）

        Returns:
            (pid, session_id) 元组，或 None
        """
        # 验证 TTY 路径格式
        if not tty.startswith("/dev/"):
            logger.error(f"Invalid TTY path: {tty}")
            return None
        logger.info(f"Waiting for Claude to start on TTY: {tty}")
        start_time = time.time()

        while time.time() - start_time < timeout_seconds:
            try:
                # 使用 lsof 查找 TTY 对应的进程
                result = subprocess.run(
                    ["lsof", "-t", tty], capture_output=True, text=True, timeout=2
                )
                pids = result.stdout.strip().split("\n")
                for pid_str in pids:
                    if pid_str:
                        pid = int(pid_str)
                        # 简单检查是否是 Claude 进程（通过 ps 命令获取命令行）
                        try:
                            cmd_result = subprocess.run(
                                ["ps", "-p", str(pid), "-o", "command="],
                                capture_output=True,
                                text=True,
                                timeout=2,
                            )
                            cmdline = cmd_result.stdout.strip()
                            if "claude" in cmdline:
                                # 新会话在收到第一条消息前可能还没有落盘 session_id。
                                # PID 和 TTY 已足以定位并注入首条消息，session_id 可在
                                # on_injection_success 后续捕获并绑定。
                                session_id = self._read_session_id(pid)
                                logger.info(
                                    f"Claude started on TTY {tty}: "
                                    f"PID={pid}, SessionID={session_id or 'pending'}"
                                )
                                return (pid, session_id)
                        except Exception as e:
                            logger.debug(f"Error checking process {pid}: {e}")
                            continue
            except Exception as e:
                logger.debug(f"Error in wait_for_claude_start: {e}")
            time.sleep(0.5)

        logger.warning(f"Timeout waiting for Claude to start on TTY: {tty}")
        return None

    def _start_new_session(self) -> Dict[str, Any]:
        """启动新会话流程"""
        logger.info("Starting new Claude session")

        # 通过终端应用自身的 AppleScript 接口直接执行命令，避免出现
        # “终端已打开，但 System Events 注入失败”留下空窗口的情况。
        command = self.build_new_session_command()
        terminal_result = self.open_new_terminal("Terminal", command)
        if not terminal_result["success"]:
            logger.warning(
                f"Failed to open Terminal, trying iTerm2: {terminal_result['reason']}"
            )
            terminal_result = self.open_new_terminal("iTerm2", command)
            if not terminal_result["success"]:
                logger.error(
                    f"Failed to open any terminal: {terminal_result['reason']}"
                )
                return {
                    "found": False,
                    "reason": "terminal_open_failed",
                    "method": "new",
                }

        # 等待 Claude 启动
        pid_session = self.wait_for_claude_start(terminal_result["tty"])
        if pid_session:
            pid, session_id = pid_session
            return {
                "found": True,
                "method": "new",
                "app": terminal_result["app"],
                "window": terminal_result["window"],
                "tty": terminal_result["tty"],
                "pid": pid,
                "session_id": session_id,
            }

        logger.error("Failed to wait for Claude to start")
        return {"found": False, "reason": "claude_start_timeout", "method": "new"}

    def _resume_session(self, session) -> Dict[str, Any]:
        """恢复会话流程"""

        session_id = session.consumer_session_id
        logger.info(f"Resuming Claude session: {session_id}")

        # 防御性检查：文件不存在则直接失败
        if not self._check_session_exists(session_id):
            logger.error(f"Cannot resume: CSID {session_id} not found locally")
            return {"found": False, "reason": "csid_not_found", "method": "resume"}

        # 通过终端应用自身接口直接执行 resume 命令。
        command = self.build_resume_command(session_id)
        terminal_result = self.open_new_terminal("Terminal", command)
        if not terminal_result["success"]:
            terminal_result = self.open_new_terminal("iTerm2", command)
            if not terminal_result["success"]:
                logger.error(
                    f"Failed to open any terminal: {terminal_result['reason']}"
                )
                return {
                    "found": False,
                    "reason": "terminal_open_failed",
                    "method": "resume",
                }

        # 等待 Claude 启动
        pid_session = self.wait_for_claude_start(terminal_result["tty"])
        if pid_session:
            pid, new_session_id = pid_session
            return {
                "found": True,
                "method": "resume",
                "app": terminal_result["app"],
                "window": terminal_result["window"],
                "tty": terminal_result["tty"],
                "pid": pid,
                "session_id": new_session_id,
            }

        logger.error("Failed to wait for Claude to resume")
        return {"found": False, "reason": "claude_resume_timeout", "method": "resume"}

    def select_new_session_strategy(self, session=None) -> str:
        """选择新会话策略（增加文件存在性检查）"""

        if session and session.consumer_session_id:
            # 检查本地 jsonl 文件是否存在
            if self._check_session_exists(session.consumer_session_id):
                return "resume"
            else:
                logger.warning(
                    f"CSID {session.consumer_session_id} not found locally, using 'new' strategy"
                )
        return "new"

    def find_window(self, session=None) -> Dict[str, Any]:
        """
        统一窗口查找流程（v3.0 简化版）

        Args:
            session: GatewaySession 对象（可选，用于支持会话感知的RPA实现）

        Returns:
            {'found': bool, 'reason': str, 'method': str, ...}
        """

        # 优先尝试 PID 定位
        if session and session.pid:
            result = self._find_by_pid(session.pid)
            if result["found"]:
                result["method"] = "pid"
                return result
            logger.warning(f"PID {session.pid} not found, trying fallback methods")

            # PID 定位失败，根据是否有 consumer_session_id 决定策略
            strategy = self.select_new_session_strategy(session)
            if strategy == "resume":
                resume_result = self._resume_session(session)
                if resume_result["found"]:
                    return resume_result
                logger.warning(
                    f"Resume failed, falling back to new session: {resume_result['reason']}"
                )

        # 尝试新开会话
        new_result = self._start_new_session()
        if new_result["found"]:
            return new_result

        # 不再回退到标题匹配
        return {"found": False, "reason": "all_strategies_failed", "method": "none"}

    # 兼容性接口：保持向后兼容（旧代码仍可调用）
    def find_window_compat(
        self, pid: Optional[int] = None, session_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        兼容性接口（用于向后兼容旧代码）

        Args:
            pid: 进程ID（可选）
            session_id: 会话ID（可选）

        Returns:
            {'found': bool, 'reason': str, 'method': str, ...}
        """
        # 创建临时 session 对象用于兼容
        from src.models.gateway_session import GatewaySession

        if pid or session_id:
            # 构建临时 session 对象
            temp_session = GatewaySession()
            temp_session.pid = pid
            temp_session.consumer_session_id = session_id
            return self.find_window(session=temp_session)

        return self.find_window(session=None)


def find_claude_window() -> Dict[str, Any]:
    """查找 Claude Code 终端窗口"""
    script = """
    tell application "System Events"
        set foundWindows to {}

        -- 查找 Terminal 中包含 "claude" 的窗口
        try
            tell process "Terminal"
                repeat with w in windows
                    set winName to name of w
                    if winName contains "claude" or winName contains "Claude" then
                        set end of foundWindows to {app:"Terminal", window:winName}
                    end if
                end repeat
            end tell
        end try

        -- 查找 iTerm2 中包含 "claude" 的窗口
        try
            tell process "iTerm2"
                repeat with w in windows
                    set winName to name of w
                    if winName contains "claude" or winName contains "Claude" then
                        set end of foundWindows to {app:"iTerm2", window:winName}
                    end if
                end repeat
            end tell
        end try

        if (count of foundWindows) > 0 then
            return item 1 of foundWindows
        else
            return {app:"none"}
        end if
    end tell
    """

    try:
        result = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=5
        )

        output = result.stdout.strip()
        if "Terminal" in output or "iTerm2" in output:
            return {"found": True, "output": output}
        return {"found": False}

    except Exception as e:
        logger.error(f"Error finding window: {e}")
        return {"found": False}


def activate_and_paste(
    text: str, target_app: Optional[str] = None, tty: Optional[str] = None
) -> Tuple[bool, str]:
    """
    通过终端应用自身的 AppleScript 接口发送文本。

    不使用 System Events 模拟 Command-V/Return；文本与 TTY 通过 argv
    传给 osascript，避免权限依赖和 AppleScript 字符串插值。
    """

    if not target_app:
        window_info = find_claude_window()
        if window_info.get("found"):
            if "Terminal" in window_info.get("output", ""):
                target_app = "Terminal"
            elif "iTerm2" in window_info.get("output", ""):
                target_app = "iTerm2"
        else:
            target_app = "Terminal"

    logger.info(f"Target app: {target_app}, tty: {tty}")

    # 验证目标应用是允许的
    allowed_apps = ["Terminal", "iTerm2"]
    if target_app not in allowed_apps:
        logger.error(f"Invalid target app: {target_app}")
        return False, f"Invalid application: {target_app}"

    if target_app == "Terminal":
        script = """
        on run argv
            set messageText to item 1 of argv
            set targetTTY to item 2 of argv

            tell application "Terminal"
                if targetTTY is "" then
                    if (count of windows) is 0 then return "ERROR: no terminal window"
                    set targetTab to selected tab of front window
                    if messageText is "" then
                        do script "" in targetTab
                    else
                        do script messageText in targetTab
                        delay 0.2
                        do script "" in targetTab
                    end if
                    activate
                    return "SUCCESS"
                end if

                -- 匹配即投递：循环命中时立即 do script（2026-08-24 错投事故：
                -- 旧实现保存位置型 tab 引用，set index 重排窗口后惰性解析到
                -- 其他窗口的 tab，消息打进错误终端）
                set sentMain to my sendToTTY(messageText, targetTTY, true)
                if sentMain is false then return "ERROR: target terminal tab not found"
                if messageText is not "" then
                    delay 0.2
                    -- 提交回车前重新按 tty 定位（免疫 delay 期间的重排）
                    my sendToTTY("", targetTTY, false)
                end if
                activate
                return "SUCCESS"
            end tell
        end run

        on sendToTTY(msgText, targetTTY, bringFront)
            tell application "Terminal"
                repeat with w in windows
                    repeat with t in tabs of w
                        if (tty of t) as text is targetTTY then
                            do script msgText in t
                            if bringFront then
                                set index of w to 1
                            end if
                            return true
                        end if
                    end repeat
                end repeat
                return false
            end tell
        end sendToTTY
        """
    else:
        script = """
        on run argv
            set messageText to item 1 of argv
            set targetTTY to item 2 of argv

            tell application "iTerm2"
                if targetTTY is "" then
                    if (count of windows) is 0 then return "ERROR: no iterm window"
                    set targetSession to current session of current window
                    if messageText is "" then
                        tell targetSession to write text ""
                    else
                        tell targetSession to write text messageText
                        delay 0.2
                        tell targetSession to write text ""
                    end if
                    activate
                    return "SUCCESS"
                end if

                -- 匹配即投递（同 Terminal：杜绝位置引用错投）
                set sentMain to my sendToTTY(messageText, targetTTY, true)
                if sentMain is false then return "ERROR: target iTerm2 session not found"
                if messageText is not "" then
                    delay 0.2
                    my sendToTTY("", targetTTY, false)
                end if
                activate
                return "SUCCESS"
            end tell
        end run

        on sendToTTY(msgText, targetTTY, bringFront)
            tell application "iTerm2"
                repeat with w in windows
                    repeat with p in tabs of w
                        repeat with s in sessions of p
                            if (tty of s) as text is targetTTY then
                                tell s to write text msgText
                                if bringFront then
                                    set index of w to 1
                                end if
                                return true
                            end if
                        end repeat
                    end repeat
                end repeat
                return false
            end tell
        end sendToTTY
        """

    try:
        result = subprocess.run(
            ["osascript", "-e", script, "--", text, tty or ""],
            capture_output=True,
            text=True,
            timeout=10,
        )

        if "SUCCESS" in result.stdout:
            return True, f"Message sent to {target_app}"
        else:
            error = result.stderr or result.stdout
            return False, f"AppleScript failed: {error}"

    except subprocess.TimeoutExpired:
        return False, "AppleScript timeout"
    except Exception as e:
        return False, f"Error: {e}"


if __name__ == "__main__":
    # 测试
    print("Testing Claude Code locator...")

    window = find_claude_window()
    print(f"Window found: {window}")

    # 测试粘贴（注释掉避免误触发）
    # success, msg = activate_and_paste("echo 'Test from locator'")
    # print(f"Paste test: {success} - {msg}")
