#!/usr/bin/env python3
"""
Claude Code 状态检测器

通过 AppleScript 读取 Terminal tab 状态，判断 Claude 当前工作状态。
三层信号：tab busy 属性 + title spinner + 进程 CPU。
"""

from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

logger = logging.getLogger("watchdog.detector")


class ClaudeState(Enum):
    IDLE = "IDLE"  # 等待输入
    WORKING = "WORKING"  # 处理中
    BLOCKED = "BLOCKED"  # 等待授权
    DEAD = "DEAD"  # 进程不存在


# Braille spinner 字符集 (Claude Code 使用)
SPINNER_CHARS = set("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⠂⠐")


@dataclass
class StateSnapshot:
    state: ClaudeState
    since: str
    idle_seconds: float
    last_working: str
    pid: int
    tab_index: int

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d


# Project root — three levels up from src/watchdog/
_PROJECT_DIR = Path(__file__).resolve().parent.parent.parent


class StateDetector:
    """Claude Code 状态检测器"""

    def __init__(self, state_file: Path = None):
        self._state_file = state_file or _PROJECT_DIR / "data" / "state.json"
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._last_state = ClaudeState.DEAD
        self._state_since = datetime.now()
        self._last_working = datetime.now()
        self._claude_pid = 0
        self._claude_tab = 0

    def detect(self) -> StateSnapshot:
        """执行一次完整状态检测，返回快照"""
        pid = self._find_claude_pid()
        if pid == 0:
            new_state = ClaudeState.DEAD
        else:
            tab_info = self._read_terminal_tab()
            new_state = self._judge_state(tab_info, pid)

        now = datetime.now()

        # 状态变化时更新 since
        if new_state != self._last_state:
            logger.info(f"State changed: {self._last_state.value} → {new_state.value}")
            self._state_since = now
            self._last_state = new_state

        if new_state == ClaudeState.WORKING:
            self._last_working = now

        self._claude_pid = pid

        idle_seconds = (
            (now - self._state_since).total_seconds()
            if new_state == ClaudeState.IDLE
            else 0.0
        )

        snapshot = StateSnapshot(
            state=new_state,
            since=self._state_since.isoformat(),
            idle_seconds=round(idle_seconds, 1),
            last_working=self._last_working.isoformat(),
            pid=pid,
            tab_index=self._claude_tab,
        )

        self._write_state(snapshot)
        return snapshot

    def _find_claude_pid(self) -> int:
        """查找 claude 进程 PID（取 CPU 最高的那个）"""
        try:
            result = subprocess.run(
                ["pgrep", "-x", "claude"], capture_output=True, text=True, timeout=3
            )
            pids = [int(p) for p in result.stdout.strip().split("\n") if p.strip()]
            if not pids:
                return 0
            # 多个 claude 进程时取第一个（主进程）
            return pids[0]
        except Exception:
            return 0

    def _read_terminal_tab(self) -> dict:
        """通过 AppleScript 读取包含 claude 的 Terminal tab 信息"""
        script = """
        tell application "Terminal"
            repeat with i from 1 to (count of tabs of window 1)
                set tabProcs to processes of tab i of window 1
                if tabProcs contains "claude" then
                    set isBusy to busy of tab i of window 1
                    set tabTitle to custom title of tab i of window 1
                    return "idx=" & i & "|busy=" & isBusy & "|title=" & tabTitle
                end if
            end repeat
            return "not_found"
        end tell
        """
        try:
            result = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=5
            )
            output = result.stdout.strip()
            if output == "not_found" or not output:
                return {"found": False}

            info = {}
            for part in output.split("|"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    info[k.strip()] = v.strip()

            self._claude_tab = int(info.get("idx", 0))
            return {
                "found": True,
                "busy": info.get("busy", "").lower() == "true",
                "title": info.get("title", ""),
            }
        except Exception as e:
            logger.error(f"AppleScript error: {e}")
            return {"found": False}

    def _judge_state(self, tab_info: dict, pid: int) -> ClaudeState:
        """根据多层信号判定 Claude 状态"""
        if not tab_info.get("found"):
            # Tab 找不到但进程在 → 可能在后台
            return ClaudeState.IDLE

        title = tab_info.get("title", "")
        busy = tab_info.get("busy", False)

        # L1: title 含 spinner 字符 → WORKING
        if any(c in SPINNER_CHARS for c in title):
            return ClaudeState.WORKING

        # L2: busy=true 但无 spinner → 可能刚完成或在等待
        if busy:
            # 检查是否有 "❯" 提示符（IDLE 标志）
            if "❯" in title or ">" in title:
                return ClaudeState.IDLE
            return ClaudeState.WORKING

        # L3: busy=false → IDLE
        return ClaudeState.IDLE

    def _write_state(self, snapshot: StateSnapshot) -> None:
        """写入状态快照到 JSON 文件"""
        try:
            self._state_file.write_text(
                json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2)
            )
        except Exception as e:
            logger.error(f"Failed to write state: {e}")
