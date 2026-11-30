"""
Watchdog MCP 工具

提供 watchdog 服务的 MCP 接口，包括状态查询、任务管理等功能。
"""

import logging
from typing import Any, Dict

from src.core.auth import get_admin_token
from src.watchdog.state_detector import StateDetector
from src.watchdog.task_queue import TaskQueue

logger = logging.getLogger(__name__)


def _verify_admin_token(args: Dict[str, Any]) -> None:
    """验证 MCP 工具调用中的管理员令牌（C06 安全修复）"""
    admin_token = args.get("admin_token")
    if not admin_token or admin_token != get_admin_token():
        raise ValueError("Unauthorized: invalid admin_token")


def get_status(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    获取 watchdog 当前状态

    返回 Claude Code 工作状态和任务队列信息

    Returns:
        Dict containing:
        - state: 当前状态 (IDLE/WORKING/BLOCKED/DEAD)
        - idle_seconds: 空闲秒数
        - pending_count: 待执行任务数
        - current_task: 当前执行中的任务
    """
    try:
        _verify_admin_token(args)
        detector = StateDetector()
        snapshot = detector.detect()

        task_queue = TaskQueue()
        pending_count = task_queue.pending_count()
        current_task = task_queue.current_injected()

        result = {
            "success": True,
            "data": {
                "state": snapshot.state.value,
                "idle_seconds": snapshot.idle_seconds,
                "since": snapshot.since,
                "pid": snapshot.pid,
                "pending_count": pending_count,
                "current_task": (
                    {
                        "id": current_task.id,
                        "content": current_task.content[:100],
                    }
                    if current_task
                    else None
                ),
            },
        }
        return result
    except Exception as e:
        logger.error(f"Failed to get watchdog status: {e}")
        return {"success": False, "error": str(e)}


def add_tasks(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    添加任务到队列

    Args:
        parent_task: 父任务标识
        tasks: 任务内容列表

    Returns:
        添加结果
    """
    try:
        _verify_admin_token(args)
        parent_task = args.get("parent_task", "manual")
        tasks = args.get("tasks", [])

        if not tasks:
            return {"success": False, "error": "No tasks provided"}

        task_queue = TaskQueue()
        count = task_queue.add_tasks(parent_task, tasks)

        return {
            "success": True,
            "data": {"added_count": count, "parent_task": parent_task},
        }
    except Exception as e:
        logger.error(f"Failed to add tasks: {e}")
        return {"success": False, "error": str(e)}


def clear_tasks(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    清空任务队列

    Returns:
        清空结果
    """
    try:
        _verify_admin_token(args)
        task_queue = TaskQueue()
        task_queue.clear_all()

        return {"success": True, "data": {"message": "Task queue cleared"}}
    except Exception as e:
        logger.error(f"Failed to clear tasks: {e}")
        return {"success": False, "error": str(e)}


def list_tasks(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    列出所有任务

    Returns:
        任务列表
    """
    try:
        _verify_admin_token(args)
        task_queue = TaskQueue()
        tasks = task_queue.list_all()

        return {
            "success": True,
            "data": {
                "tasks": [
                    {
                        "id": t.id,
                        "parent_task": t.parent_task,
                        "sequence": t.sequence,
                        "content": t.content[:200],
                        "status": t.status,
                        "created_at": t.created_at,
                    }
                    for t in tasks
                ],
                "total_count": len(tasks),
            },
        }
    except Exception as e:
        logger.error(f"Failed to list tasks: {e}")
        return {"success": False, "error": str(e)}
