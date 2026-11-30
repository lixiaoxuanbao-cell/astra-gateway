#!/usr/bin/env python3
"""
任务队列管理

基于 PostgreSQL 的任务队列，支持任务拆解后逐步注入。
集成 astra_gateway 统一数据库。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from src.core.database import get_db_session
from src.models.watchdog import WatchdogTask

logger = logging.getLogger("watchdog.task_queue")


@dataclass
class Task:
    id: int
    parent_task: str
    sequence: int
    content: str
    status: str
    created_at: str
    injected_at: Optional[str] = None
    completed_at: Optional[str] = None


class TaskQueue:
    """PostgreSQL 任务队列"""

    def __init__(self):
        """初始化任务队列（使用统一 PostgreSQL 数据库）"""

    def add_tasks(self, parent_task: str, tasks: List[str]) -> int:
        """批量添加拆解后的子任务，按顺序编号"""
        try:
            with get_db_session() as db:
                for i, content in enumerate(tasks):
                    task = WatchdogTask(
                        parent_task=parent_task,
                        sequence=i + 1,
                        content=content,
                        status="pending",
                    )
                    db.add(task)
                db.commit()
            logger.info(f"Added {len(tasks)} tasks for '{parent_task}'")
            return len(tasks)
        except Exception as e:
            logger.error(f"Failed to add tasks: {e}")
            return 0

    def next_pending(self) -> Optional[Task]:
        """获取下一个待执行的任务（sequence 最小的 pending）"""
        try:
            with get_db_session() as db:
                task = (
                    db.query(WatchdogTask)
                    .filter(WatchdogTask.status == "pending")
                    .order_by(WatchdogTask.sequence.asc())
                    .first()
                )

                if not task:
                    return None

                return Task(
                    id=task.id,
                    parent_task=task.parent_task,
                    sequence=task.sequence,
                    content=task.content,
                    status=task.status,
                    created_at=task.created_at.isoformat() if task.created_at else None,
                    injected_at=(
                        task.injected_at.isoformat() if task.injected_at else None
                    ),
                    completed_at=(
                        task.completed_at.isoformat() if task.completed_at else None
                    ),
                )
        except Exception as e:
            logger.error(f"Failed to get next pending task: {e}")
            return None

    def mark_injected(self, task_id: int) -> None:
        """标记任务为已注入"""
        try:
            with get_db_session() as db:
                task = db.query(WatchdogTask).filter(WatchdogTask.id == task_id).first()
                if task:
                    task.status = "injected"
                    task.injected_at = datetime.now()
                    db.commit()
                    logger.info(f"Task {task_id} marked as injected")
        except Exception as e:
            logger.error(f"Failed to mark task {task_id} as injected: {e}")

    def mark_completed(self, task_id: int) -> None:
        """标记任务为已完成"""
        try:
            with get_db_session() as db:
                task = db.query(WatchdogTask).filter(WatchdogTask.id == task_id).first()
                if task:
                    task.status = "completed"
                    task.completed_at = datetime.now()
                    db.commit()
                    logger.info(f"Task {task_id} marked as completed")
        except Exception as e:
            logger.error(f"Failed to mark task {task_id} as completed: {e}")

    def current_injected(self) -> Optional[Task]:
        """获取当前正在执行的任务（status=injected）"""
        try:
            with get_db_session() as db:
                task = (
                    db.query(WatchdogTask)
                    .filter(WatchdogTask.status == "injected")
                    .order_by(WatchdogTask.sequence.asc())
                    .first()
                )

                if not task:
                    return None

                return Task(
                    id=task.id,
                    parent_task=task.parent_task,
                    sequence=task.sequence,
                    content=task.content,
                    status=task.status,
                    created_at=task.created_at.isoformat() if task.created_at else None,
                    injected_at=(
                        task.injected_at.isoformat() if task.injected_at else None
                    ),
                    completed_at=(
                        task.completed_at.isoformat() if task.completed_at else None
                    ),
                )
        except Exception as e:
            logger.error(f"Failed to get current injected task: {e}")
            return None

    def pending_count(self) -> int:
        """待执行任务数"""
        try:
            with get_db_session() as db:
                return (
                    db.query(WatchdogTask)
                    .filter(WatchdogTask.status == "pending")
                    .count()
                )
        except Exception as e:
            logger.error(f"Failed to get pending count: {e}")
            return 0

    def clear_all(self) -> None:
        """清空所有任务（用于新一轮任务拆解）"""
        try:
            with get_db_session() as db:
                db.query(WatchdogTask).delete()
                db.commit()
            logger.info("Task queue cleared")
        except Exception as e:
            logger.error(f"Failed to clear task queue: {e}")

    def list_all(self) -> List[Task]:
        """列出所有任务"""
        try:
            with get_db_session() as db:
                tasks = (
                    db.query(WatchdogTask).order_by(WatchdogTask.sequence.asc()).all()
                )

                return [
                    Task(
                        id=t.id,
                        parent_task=t.parent_task,
                        sequence=t.sequence,
                        content=t.content,
                        status=t.status,
                        created_at=t.created_at.isoformat() if t.created_at else None,
                        injected_at=(
                            t.injected_at.isoformat() if t.injected_at else None
                        ),
                        completed_at=(
                            t.completed_at.isoformat() if t.completed_at else None
                        ),
                    )
                    for t in tasks
                ]
        except Exception as e:
            logger.error(f"Failed to list tasks: {e}")
            return []
