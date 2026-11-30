"""
Watchdog - Claude Code 状态检测与任务注入编排器

持续检测 Claude Code 工作状态，在空闲时自动注入下一个任务。
"""

from .claude_watchdog import ClaudeWatchdog
from .state_detector import ClaudeState, StateDetector, StateSnapshot
from .task_queue import Task, TaskQueue

__all__ = [
    "ClaudeWatchdog",
    "StateDetector",
    "ClaudeState",
    "StateSnapshot",
    "TaskQueue",
    "Task",
]
