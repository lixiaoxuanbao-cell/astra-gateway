"""
chat 桥接端点 —— AIService 同步推理调用 → Agent（Gemini）。

POST /v1/chat/completions   OpenAI 兼容：messages 原样入工单，挂起等回写
POST /sync                  媒体同步段（input_review/planning/plan_review）
GET  /chat-bridge/tasks/{id} 观察工单（运维排查用）

鉴权：Authorization: Bearer <PARENT_MEDIA_ADAPTER_SECRET>（与媒体线共用）。
挂起上限 CHAT_BRIDGE_TIMEOUT_SECONDS（默认 420s，低于路线侧 timeoutMs）。
"""

import hmac
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.logging_config import get_logger
from src.services.chat_bridge_service import (
    CHAT_CAPABILITY_COMPLETION,
    CHAT_CAPABILITY_SYNC,
    ChatBridgeConfig,
    ChatBridgeConfigError,
    ChatBridgeConflictError,
    ChatBridgeValidationError,
    TicketRoutingError,
    await_chat_task,
    build_sync_specs,
    get_chat_task_view,
    messages_brief,
    resolve_idempotency_key,
    submit_chat_task,
    validate_sync_request,
)

logger = get_logger(__name__)

router = APIRouter(tags=["chat-bridge"])


class ChatMessage(BaseModel):
    """OpenAI chat 消息（宽松收口：未知字段容忍）。"""

    model_config = ConfigDict(extra="allow")

    role: str
    content: str


class ChatCompletionRequest(BaseModel):
    """OpenAI chat completion 请求（宽松收口，未消费字段透传忽略）。"""

    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1, max_length=200)
    messages: List[ChatMessage] = Field(min_length=1)


def _load_config(authorization: str) -> ChatBridgeConfig:
    """Bearer 部署密钥鉴权（常数时间比较）；通过则返回桥接配置。"""
    secret = os.environ.get("PARENT_MEDIA_ADAPTER_SECRET")
    if not secret:
        logger.error("PARENT_MEDIA_ADAPTER_SECRET is not configured")
        raise HTTPException(status_code=503, detail="chat bridge is not configured")
    scheme = "Bearer "
    if not authorization.startswith(scheme) or not hmac.compare_digest(
        authorization[len(scheme) :], secret
    ):
        raise HTTPException(status_code=401, detail="invalid deployment secret")
    try:
        return ChatBridgeConfig.from_env()
    except ChatBridgeConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


_MEDIA_WORK_ORDER_FIELDS = (
    "stage",
    "target",
    "targetDigest",
    "policyVersion",
    "promptVersion",
    "revisionInstructions",
)


def _reject_media_work_order(extra: Dict[str, Any]) -> None:
    """完整媒体工单只能走 /sync（或 /api/v1/chat-bridge/sync），禁止进入聊天补全。"""
    if any(field in extra for field in _MEDIA_WORK_ORDER_FIELDS):
        raise HTTPException(
            status_code=422,
            detail=(
                "media work orders must use /sync or /api/v1/chat-bridge/sync, "
                "not chat completions"
            ),
        )


def _submit(db: Session, config: ChatBridgeConfig, **kwargs: Any) -> Tuple[Any, bool]:
    """统一提交流程：路由异常 → HTTP 状态码。"""
    try:
        task, created = submit_chat_task(db, config, **kwargs)
    except ChatBridgeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ChatBridgeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TicketRoutingError as exc:
        logger.error(f"chat-bridge ticket routing failure: {exc}")
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return task, created


@router.post("/v1/chat/completions")
@router.post("/chat/completions")
async def chat_completions(
    request: ChatCompletionRequest,
    authorization: str = Header(...),
    x_async: Optional[str] = Header(None, alias="X-Async"),
    prefer: Optional[str] = Header(None, alias="Prefer"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
) -> Any:
    """chat 路线桥接：messages 原样搬运，挂起等待 Agent 回写。
    支持 Header X-Async: true 或 Prefer: respond-async opt-in 异步提交。
    """
    config = _load_config(authorization)
    _reject_media_work_order(request.model_extra or {})
    messages = [m.model_dump() for m in request.messages]
    brief = messages_brief(messages) or request.model
    task, created = _submit(
        db,
        config,
        capability=CHAT_CAPABILITY_COMPLETION,
        model=request.model,
        brief=brief,
        specs={"messages": messages, "model": request.model},
        idempotency_key=x_idempotency_key,
        raw_request=request.model_dump(mode="json"),
    )
    extra = getattr(request, "model_extra", {}) or {}
    is_async_requested = (
        (x_async is not None and x_async.lower() in ("true", "1"))
        or prefer == "respond-async"
        or bool(extra.get("async"))
        or bool(getattr(request, "async_mode", False))
    )
    if is_async_requested:
        poll_url = f"/api/v1/chat-bridge/tasks/{task.task_id}"
        return JSONResponse(
            status_code=202,
            content={
                "task_id": task.task_id,
                "status": "queued",
                "poll_url": poll_url,
            },
            headers={"Location": poll_url},
        )
    outcome = await await_chat_task(db, config, task.task_id)
    if outcome["outcome"] == "succeeded":
        content = (outcome.get("result") or {}).get("content", "")
        return _completion_envelope(task.task_id, request.model, content)
    if outcome["outcome"] == "failed":
        error = outcome.get("error", {})
        raise HTTPException(
            status_code=502,
            detail=f"{error.get('code', 'CHAT_FAILED')}: "
            f"{error.get('message', '')}",
        )
    poll_url = f"/api/v1/chat-bridge/tasks/{task.task_id}"
    raise HTTPException(
        status_code=504,
        detail=f"chat workorder timeout (task_id: {task.task_id})",
        headers={
            "X-Task-ID": task.task_id,
            "X-Poll-URL": poll_url,
            "Location": poll_url,
        },
    )


def _async_requested(
    x_async: Optional[str], prefer: Optional[str], body_async: Optional[bool]
) -> bool:
    """X-Async: true / Prefer: respond-async / body.async=true 任一即异步 opt-in。"""
    return (
        (x_async is not None and x_async.strip().lower() in ("true", "1"))
        or (prefer is not None and "respond-async" in prefer.lower())
        or body_async is True
    )


def _poll_headers(task_id: str) -> Dict[str, str]:
    poll_url = f"/api/v1/chat-bridge/tasks/{task_id}"
    return {"X-Task-ID": task_id, "X-Poll-URL": poll_url, "Location": poll_url}


def _ack_202(task_id: str) -> JSONResponse:
    """异步确认：固定三字段，Location 与 poll_url 一致；已完成任务的重放也只回这一句。"""
    poll_url = f"/api/v1/chat-bridge/tasks/{task_id}"
    return JSONResponse(
        status_code=202,
        content={"task_id": task_id, "status": "queued", "poll_url": poll_url},
        headers={"Location": poll_url},
    )


def _admit_sync(
    db: Session,
    config: ChatBridgeConfig,
    body: Dict[str, Any],
    header_key: Optional[str],
) -> Tuple[Any, bool, str]:
    """校验 @3 完整工单并原子绑定。返回 (task, created, stage)。

    准入（storybook-only）在 submit_chat_task 内、历史重放/409 之后执行。
    """
    try:
        stage = validate_sync_request(body, admit=False)
        specs = build_sync_specs(body, stage)
    except ChatBridgeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        idempotency_key = resolve_idempotency_key(
            header_key, body.get("idempotency_key"), body.get("requestId")
        )
    except ChatBridgeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    task, created = _submit(
        db,
        config,
        capability=CHAT_CAPABILITY_SYNC,
        model=body["model"],
        brief=f"stage={stage}",
        specs=specs,
        stage=stage,
        provenance=body["provenance"],
        currency=(body.get("limits") or {}).get("currency", "CNY"),
        idempotency_key=idempotency_key,
        raw_request=body,
    )
    return task, created, stage


@router.post("/sync")
@router.post("/chat-bridge/sync")
@router.post("/api/v1/chat-bridge/sync")
async def sync_stage(
    body: Dict[str, Any],
    authorization: str = Header(...),
    x_async: Optional[str] = Header(None, alias="X-Async"),
    prefer: Optional[str] = Header(None, alias="Prefer"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
) -> Any:
    """媒体非 render 四阶段（input_review/planning/plan_review/post_review）。

    异步（AIService 默认）：202 {task_id,status:"queued",poll_url}，GET 轮询同一 task。
    兼容同步：挂起等待；超时 504 并保留 X-Task-ID/X-Poll-URL/Location，后台任务继续，
    调用方观察原 task 或用同 key 同 payload 重发，绝不新建执行。
    """
    config = _load_config(authorization)
    task, _created, _stage = _admit_sync(db, config, body, x_idempotency_key)
    if _async_requested(x_async, prefer, body.get("async")):
        return _ack_202(task.task_id)

    outcome = await await_chat_task(db, config, task.task_id)
    if outcome["outcome"] == "timeout":
        raise HTTPException(
            status_code=504,
            detail=f"chat workorder timeout (task_id: {task.task_id})",
            headers=_poll_headers(task.task_id),
        )
    # 兼容同步响应与 GET 观察共用同一个确定性投影，不另行拼装回执
    db.expire_all()
    view = get_chat_task_view(db, config.principal, task.task_id)
    result = (view or {}).get("result")
    if isinstance(result, dict) and result.get("schemaVersion") == 1:
        return result
    error = (view or {}).get("error") or outcome.get("error") or {}
    raise HTTPException(
        status_code=502,
        detail=f"{error.get('code', 'CHAT_FAILED')}: {error.get('message', '')}",
    )


@router.post("/chat-bridge/tasks", status_code=202)
@router.post("/api/v1/chat-bridge/tasks", status_code=202)
async def submit_async_chat_task(
    body: Dict[str, Any],
    authorization: str = Header(...),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
) -> Any:
    """统一异步任务提交入口（覆盖普通 chat 和媒体同步段，立即返回 202 queued）。"""
    config = _load_config(authorization)
    if "messages" in body:
        messages = [
            m if isinstance(m, dict) else m.model_dump()
            for m in body.get("messages", [])
        ]
        if not messages or not body.get("model"):
            raise HTTPException(status_code=422, detail="model and messages required")
        _reject_media_work_order(body)
        brief = messages_brief(messages) or str(body.get("model"))
        task, created = _submit(
            db,
            config,
            capability=CHAT_CAPABILITY_COMPLETION,
            model=body["model"],
            brief=brief,
            specs={"messages": messages, "model": body["model"]},
            idempotency_key=x_idempotency_key or body.get("idempotency_key"),
            raw_request=body,
        )
        return _ack_202(task.task_id)
    if "stage" in body:
        task, _created, _stage = _admit_sync(db, config, body, x_idempotency_key)
        return _ack_202(task.task_id)
    raise HTTPException(status_code=422, detail="unrecognized task request payload")


@router.get("/chat-bridge/tasks/{task_id}")
@router.get("/api/v1/chat-bridge/tasks/{task_id}")
async def observe_task(
    task_id: str,
    authorization: str = Header(...),
    db: Session = Depends(get_db),
) -> dict:
    """观察 chat 工单（纯只读；支持完整结果与模型/阶段输出取回）。"""
    config = _load_config(authorization)
    view = get_chat_task_view(db, config.principal, task_id)
    if view is None:
        raise HTTPException(status_code=404, detail="unknown task")
    return view


def _completion_envelope(task_id: str, model: str, content: str) -> dict:
    """OpenAI chat completion 响应形状。"""
    return {
        "id": f"chatcmpl-{task_id}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
