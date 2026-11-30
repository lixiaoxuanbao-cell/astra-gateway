"""
Parent media 异步渲染适配器端点（契约 §2/§5）。

POST /api/v1/parent-media/tasks          → 202 {task_id, status:"queued"}
GET  /api/v1/parent-media/tasks/{task_id} → 200 契约形状 / 404

鉴权：Authorization: Bearer <PARENT_MEDIA_ADAPTER_SECRET>
（环境变量，无默认值——未配置即 503，凭证比对用常数时间比较）。
"""

import hmac
import os
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.logging_config import get_logger
from src.services.parent_media_contracts import ParentMediaRenderRequestByVersion
from src.services.parent_media_service import (
    ParentMediaConfig,
    ParentMediaConflictError,
    ParentMediaDigestError,
    TicketRoutingError,
    UnsupportedRenderError,
    get_task_view,
    submit_render_task,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/parent-media", tags=["parent-media"])


def _load_config(authorization: str) -> ParentMediaConfig:
    """Bearer 部署密钥鉴权；通过则返回 principal 等配置。"""
    secret = os.environ.get("PARENT_MEDIA_ADAPTER_SECRET")
    if not secret:
        logger.error("PARENT_MEDIA_ADAPTER_SECRET is not configured")
        raise HTTPException(
            status_code=503, detail="parent media adapter is not configured"
        )
    scheme = "Bearer "
    if not authorization.startswith(scheme) or not hmac.compare_digest(
        authorization[len(scheme) :], secret
    ):
        raise HTTPException(status_code=401, detail="invalid deployment secret")
    return ParentMediaConfig.from_env()


@router.post("/tasks", status_code=202)
async def submit_task(
    request: ParentMediaRenderRequestByVersion,
    response: Response,
    authorization: str = Header(...),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
) -> dict:
    """提交渲染任务：验证 → 原子幂等入库 → 写工单票 → 202 确认。

    render 永远是异步通道（X-Async / Prefer 仅为客户端声明，无同步兼容路径）；
    body 严格 JSON，不接受 async 字段。请求头 key 与 body key 不一致 → 422。
    """
    config = _load_config(authorization)
    if x_idempotency_key is not None and x_idempotency_key != request.idempotency_key:
        raise HTTPException(
            status_code=422,
            detail="X-Idempotency-Key header does not match body idempotency_key",
        )
    try:
        task, _created = submit_render_task(db, config, request)
    except ParentMediaDigestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ParentMediaConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except UnsupportedRenderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TicketRoutingError as exc:
        logger.error(f"parent-media ticket routing failure: {exc}")
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # 契约规定：即使任务已完成，重放提交也只回这一句确认；
    # Location 指向标准轮询地址（通用异步任务协议）
    response.headers["Location"] = f"/api/v1/parent-media/tasks/{task.task_id}"
    return {"task_id": task.task_id, "status": "queued"}


@router.get("/tasks/{task_id}")
async def observe_task(
    task_id: str,
    authorization: str = Header(...),
    db: Session = Depends(get_db),
) -> dict:
    """观察任务：GET 只读、不产生副作用，未知任务 404。"""
    config = _load_config(authorization)
    view = get_task_view(db, config.principal, task_id)
    if view is None:
        raise HTTPException(status_code=404, detail="unknown task")
    return view
