"""
Watchdog REST API

提供 watchdog 服务的 HTTP 接口。
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.core.auth import verify_admin
from src.watchdog.state_detector import StateDetector
from src.watchdog.task_queue import TaskQueue

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/watchdog", tags=["watchdog"])


class StatusResponse(BaseModel):
    """状态响应"""

    state: str
    idle_seconds: float
    since: str
    pid: int
    pending_count: int
    current_task: Optional[dict]


class AddTasksRequest(BaseModel):
    """添加任务请求"""

    parent_task: str = "manual"
    tasks: List[str]


class TaskResponse(BaseModel):
    """任务响应"""

    id: int
    parent_task: str
    sequence: int
    content: str
    status: str
    created_at: str


@router.get("/status", response_model=StatusResponse)
async def get_status(admin: bool = Depends(verify_admin)):
    """
    获取 watchdog 当前状态

    返回 Claude Code 工作状态和任务队列信息
    """
    try:
        detector = StateDetector()
        snapshot = detector.detect()

        task_queue = TaskQueue()
        pending_count = task_queue.pending_count()
        current_task = task_queue.current_injected()

        current_task_dict = None
        if current_task:
            current_task_dict = {
                "id": current_task.id,
                "content": current_task.content[:100],
                "sequence": current_task.sequence,
            }

        return StatusResponse(
            state=snapshot.state.value,
            idle_seconds=snapshot.idle_seconds,
            since=snapshot.since,
            pid=snapshot.pid,
            pending_count=pending_count,
            current_task=current_task_dict,
        )
    except Exception as e:
        logger.error(f"Failed to get watchdog status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tasks")
async def add_tasks(request: AddTasksRequest, admin: bool = Depends(verify_admin)):
    """
    添加任务到队列

    - **parent_task**: 父任务标识
    - **tasks**: 任务内容列表
    """
    try:
        if not request.tasks:
            raise HTTPException(status_code=400, detail="No tasks provided")

        task_queue = TaskQueue()
        count = task_queue.add_tasks(request.parent_task, request.tasks)

        return {
            "success": True,
            "added_count": count,
            "parent_task": request.parent_task,
        }
    except Exception as e:
        logger.error(f"Failed to add tasks: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/tasks")
async def clear_tasks(admin: bool = Depends(verify_admin)):
    """
    清空任务队列

    清空所有待执行和已注入的任务
    """
    try:
        task_queue = TaskQueue()
        task_queue.clear_all()

        return {"success": True, "message": "Task queue cleared"}
    except Exception as e:
        logger.error(f"Failed to clear tasks: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tasks")
async def list_tasks(admin: bool = Depends(verify_admin)):
    """
    列出所有任务

    返回所有任务及其状态
    """
    try:
        task_queue = TaskQueue()
        tasks = task_queue.list_all()

        return {
            "success": True,
            "tasks": [
                {
                    "id": t.id,
                    "parent_task": t.parent_task,
                    "sequence": t.sequence,
                    "content": t.content,
                    "status": t.status,
                    "created_at": t.created_at,
                }
                for t in tasks
            ],
            "total_count": len(tasks),
        }
    except Exception as e:
        logger.error(f"Failed to list tasks: {e}")
        raise HTTPException(status_code=500, detail=str(e))
