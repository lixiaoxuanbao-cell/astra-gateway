#!/usr/bin/env python3
"""
Claude Watchdog - 心跳检测与任务注入主编排器

职责：
1. 持续检测 Claude Code 工作状态
2. IDLE 超时后自动注入下一个任务或心跳
3. BLOCKED 时通知用户
4. DEAD 时告警
"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

# feishu_gateway 路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watchdog.state_detector import ClaudeState, StateDetector
from watchdog.task_queue import TaskQueue

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [watchdog] %(levelname)s %(message)s"
)
logger = logging.getLogger("watchdog")

# 飞书发送器路径
FEISHU_SENDER = Path(__file__).parent.parent / "sender" / "feishu_sender.py"
# Claude locator（复用现有 RPA 的注入能力）
CLAUDE_RPA_DIR = Path(
    os.environ.get(
        "CLAUDE_RPA_DIR", str(Path(__file__).resolve().parents[2])
    )
)


class ClaudeWatchdog:
    """心跳检测与任务注入编排器"""

    def __init__(
        self,
        detect_interval: int = 3,
        idle_threshold: int = 10,
        blocked_notify_interval: int = 60,
    ):
        self.detect_interval = detect_interval
        self.idle_threshold = idle_threshold
        self.blocked_notify_interval = blocked_notify_interval

        self.detector = StateDetector()
        self.task_queue = TaskQueue()

        self._last_blocked_notify = 0.0
        self._current_task_id: int | None = None
        self._running = False

        logger.info(
            f"Watchdog initialized (detect={detect_interval}s, "
            f"idle_threshold={idle_threshold}s)"
        )

    def run(self) -> None:
        """主循环：检测 → 判断 → 行动"""
        self._running = True
        logger.info("Watchdog started")

        while self._running:
            try:
                snapshot = self.detector.detect()
                self._handle_state(snapshot)
            except KeyboardInterrupt:
                logger.info("Watchdog stopped by user")
                break
            except Exception as e:
                logger.error(f"Watchdog error: {e}")

            time.sleep(self.detect_interval)

    def _handle_state(self, snapshot) -> None:
        """根据状态快照决定行动"""
        state = snapshot.state

        if state == ClaudeState.WORKING:
            # 正在工作 → 如果有 injected 任务，说明上一个注入生效了
            self._last_blocked_notify = 0.0
            return

        if state == ClaudeState.IDLE:
            self._handle_idle(snapshot)
            return

        if state == ClaudeState.BLOCKED:
            self._handle_blocked()
            return

        if state == ClaudeState.DEAD:
            self._handle_dead()
            return

    def _handle_idle(self, snapshot) -> None:
        """IDLE 状态处理：超时后注入任务或心跳"""
        if snapshot.idle_seconds < self.idle_threshold:
            return  # 还没超时，继续等

        # 先完成上一个 injected 任务（Claude 已 IDLE = 上一个做完了）
        current = self.task_queue.current_injected()
        if current:
            self.task_queue.mark_completed(current.id)
            logger.info(f"Task #{current.id} completed: {current.content[:40]}")

        # 取下一个 pending 任务
        next_task = self.task_queue.next_pending()
        if next_task:
            logger.info(f"Injecting task #{next_task.id}: {next_task.content[:50]}")
            success = self._inject_to_claude(next_task.content)
            if success:
                self.task_queue.mark_injected(next_task.id)
                self._current_task_id = next_task.id
            return

        # 无待执行任务 → 注入心跳（仅当有未完成工作上下文时）
        logger.debug("No pending tasks, Claude is idle")

    def _handle_blocked(self) -> None:
        """BLOCKED 状态处理：通知用户授权"""
        now = time.time()
        if now - self._last_blocked_notify < self.blocked_notify_interval:
            return  # 通知冷却中

        self._last_blocked_notify = now
        logger.warning("Claude is BLOCKED, notifying user")
        self._notify_feishu("Claude 等待授权", "Claude Code 需要你到终端确认权限操作")

    def _handle_dead(self) -> None:
        """DEAD 状态处理：告警"""
        logger.error("Claude process is DEAD")
        self._notify_feishu("Claude 进程停止", "Claude Code 进程已不存在，请检查终端")

    def _inject_to_claude(self, text: str) -> bool:
        """通过 claude_locator 注入文本到 Claude Code 终端"""

        try:
            # 复用 claude_locator 的 activate_and_paste
            sys.path.insert(0, str(CLAUDE_RPA_DIR))
            from claude_locator import activate_and_paste

            success, msg = activate_and_paste(text)
            if success:
                logger.info(f"Injected successfully: {msg}")
            else:
                logger.error(f"Injection failed: {msg}")
            return success
        except Exception as e:
            logger.error(f"Injection error: {e}")
            return False

    def _notify_feishu(self, title: str, content: str) -> None:
        """通过飞书发送通知"""
        import subprocess

        try:
            subprocess.run(
                [
                    "python3",
                    str(FEISHU_SENDER),
                    "--content",
                    content,
                    "--title",
                    title,
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            logger.info(f"Feishu notified: {title}")
        except Exception as e:
            logger.error(f"Feishu notify failed: {e}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Claude Watchdog")
    parser.add_argument("--interval", type=int, default=3, help="检测间隔(秒)")
    parser.add_argument(
        "--idle-threshold", type=int, default=10, help="IDLE 超时阈值(秒)"
    )
    parser.add_argument("--add-tasks", nargs="+", help="添加任务到队列")
    parser.add_argument("--parent", default="manual", help="父任务标识")
    parser.add_argument("--status", action="store_true", help="查看当前状态")
    parser.add_argument("--clear", action="store_true", help="清空任务队列")

    args = parser.parse_args()

    if args.status:
        detector = StateDetector()
        snap = detector.detect()
        queue = TaskQueue()
        print(f"State:   {snap.state.value}")
        print(f"Since:   {snap.since}")
        print(f"Idle:    {snap.idle_seconds}s")
        print(f"PID:     {snap.pid}")
        print(f"Pending: {queue.pending_count()} tasks")
        current = queue.current_injected()
        if current:
            print(f"Current: #{current.id} {current.content[:50]}")
        sys.exit(0)

    if args.clear:
        TaskQueue().clear_all()
        print("Task queue cleared")
        sys.exit(0)

    if args.add_tasks:
        queue = TaskQueue()
        queue.add_tasks(args.parent, args.add_tasks)
        print(f"Added {len(args.add_tasks)} tasks")
        sys.exit(0)

    watchdog = ClaudeWatchdog(
        detect_interval=args.interval,
        idle_threshold=args.idle_threshold,
    )
    watchdog.run()
