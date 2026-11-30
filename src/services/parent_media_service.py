"""
测试渲染管线 v4 · AIService 媒体渲染适配器服务层。

职责（契约 §2/§5/§6 的 gateway 侧兑现）：
1. 提交：验证 targetDigest → (principal, idempotency_key) 原子绑定入库 →
   同事务写一张中性工单票进 received_messages（svc_media / media.workorder.v1），
   Agent daemon 毫秒级取票渲染，直接回写 parent_media_tasks。
2. 观察：按契约精确形状出视图（多一个字段都算协议失败）。

网关不理解业务：是图是话、怎么渲染，全部由票的内容决定（管道只搬运）。
"""

import os
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple, Union

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.core.logging_config import get_logger
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask, new_task_id
from src.models.received_message import ReceivedMessage

from .parent_media_contracts import (
    ParentMediaRenderRequest,
    ParentMediaRenderRequestV4,
    digest_matches,
    digest_of,
    response_metadata_is_complete,
)

logger = get_logger(__name__)

# 中性业务标识：一个普通的媒体渲染工单，不携带任何渠道/意图语义
WORKORDER_BIZ = "media.workorder.v1"
TICKET_MESSAGE_TYPE = "media_workorder"  # String(16) 上限内
TICKET_SENDER = "svc_media"


class ParentMediaConflictError(Exception):
    """同 idempotency_key 绑定了不同 payload —— 契约规定 409，原任务不动。"""


class ParentMediaDigestError(Exception):
    """targetDigest 与 canonical(target) 不符 —— 400，不产生任何任务。"""


class TicketRoutingError(Exception):
    """工单票路由失效（consumer 不存在/未配置）—— 503，fail fast 不入库。"""


class UnsupportedRenderError(Exception):
    """当前部署无法执行的新工单 —— 422，不产生任务或票据。"""


@dataclass(frozen=True)
class ParentMediaConfig:
    """适配器配置（env 驱动，无任何默认凭证）。"""

    principal: str
    ticket_consumer_id: str
    ticket_bot_id: str

    @classmethod
    def from_env(cls) -> "ParentMediaConfig":
        return cls(
            principal=os.environ.get("PARENT_MEDIA_PRINCIPAL", "aiservice"),
            ticket_consumer_id=os.environ.get(
                "PARENT_MEDIA_TICKET_CONSUMER_ID", "antigravity"
            ),
            ticket_bot_id=os.environ.get("PARENT_MEDIA_TICKET_BOT_ID", "ops"),
        )


def _build_workorder_content(
    task_id: str, request: Union[ParentMediaRenderRequest, ParentMediaRenderRequestV4]
) -> Dict[str, Any]:
    """中性工单信封：业务字段齐全，标识不带意图。"""
    payload = request.model_dump(mode="json", exclude_none=True)
    target = payload["target"]
    return {
        "biz": WORKORDER_BIZ,
        "ref": task_id,
        "work": request.capability,
        "model": request.model,
        "brief": request.instructions,
        "specs": {
            "input": target["input"],
            "plan": target["plan"],
            "limits": payload["limits"],
            "meta": {
                "revision": request.revision,
                "policyVersion": request.policyVersion,
                "promptVersion": request.promptVersion,
                "provenance": request.provenance,
            },
        },
    }


def submit_render_task(
    db: Session,
    config: ParentMediaConfig,
    request: Union[ParentMediaRenderRequest, ParentMediaRenderRequestV4],
) -> Tuple[ParentMediaTask, bool]:
    """提交一个渲染任务。

    Returns:
        (task, created)：created=False 表示幂等命中已有绑定
        （含已完成任务的重放，契约规定同样回 202 + 原 task_id）。

    Raises:
        ParentMediaDigestError / ParentMediaConflictError / UnsupportedRenderError /
        TicketRoutingError
    """
    payload = request.model_dump(mode="json", exclude_none=True)

    # 1. 摘要门：targetDigest 必须等于 canonical(target) 的 sha256
    try:
        computed_target_digest = digest_of(payload["target"])
        full_digest = digest_of(payload)
    except ValueError as exc:
        raise ParentMediaDigestError(f"request is not canonical JSON: {exc}") from exc
    if computed_target_digest != request.targetDigest:
        raise ParentMediaDigestError(
            "targetDigest does not match canonical sha256 of target"
        )

    # 2. 快路径：绑定已存在（幂等重放或 409）
    existing = (
        db.query(ParentMediaTask)
        .filter(
            ParentMediaTask.principal == config.principal,
            ParentMediaTask.idempotency_key == request.idempotency_key,
        )
        .first()
    )
    if existing is not None:
        # 新任务存 RFC 8785 摘要；历史任务的旧算法摘要只读兼容，不改写
        if not digest_matches(existing.request_digest, payload):
            raise ParentMediaConflictError(
                "idempotency_key already bound to a different payload"
            )
        logger.info(
            f"parent-media idempotent replay: key={request.idempotency_key} "
            f"task={existing.task_id} status={existing.status}"
        )
        return existing, False

    # 3. 工单票路由必须在入库前有效（fail fast，不留孤儿任务）
    consumer = (
        db.query(Consumer)
        .filter(Consumer.consumer_id == config.ticket_consumer_id)
        .first()
    )
    if consumer is None:
        raise TicketRoutingError(
            f"ticket consumer '{config.ticket_consumer_id}' does not exist; "
            "set PARENT_MEDIA_TICKET_CONSUMER_ID to a valid consumer"
        )

    # 4. 任务 + 工单票同事务落库（唯一约束兜底并发同 key 提交）
    task_id = new_task_id()
    task = ParentMediaTask(
        task_id=task_id,
        principal=config.principal,
        idempotency_key=request.idempotency_key,
        request_digest=full_digest,
        status="queued",
        capability=request.capability,
        request_payload=payload,
    )
    ticket = ReceivedMessage(
        message_id=f"pmw_{uuid.uuid4().hex}",
        consumer_id=config.ticket_consumer_id,
        bot_id=config.ticket_bot_id,
        message_type=TICKET_MESSAGE_TYPE,
        content=_build_workorder_content(task_id, request),
        sender_id=TICKET_SENDER,
        status="pending",
    )
    db.add(task)
    db.add(ticket)
    try:
        db.flush()
        task.ticket_message_id = ticket.message_id
        db.commit()
    except IntegrityError:
        # 并发同 key：输家回滚后按既有绑定应答
        db.rollback()
        winner = (
            db.query(ParentMediaTask)
            .filter(
                ParentMediaTask.principal == config.principal,
                ParentMediaTask.idempotency_key == request.idempotency_key,
            )
            .first()
        )
        if winner is None:
            raise
        if not digest_matches(winner.request_digest, payload):
            raise ParentMediaConflictError(
                "idempotency_key already bound to a different payload"
            ) from None
        return winner, False

    logger.info(
        f"parent-media task submitted: task={task_id} capability={request.capability} "
        f"ticket={ticket.message_id} consumer={config.ticket_consumer_id}"
    )
    return task, True


def get_task_view(
    db: Session, principal: str, task_id: str
) -> Optional[Dict[str, Any]]:
    """契约 §5 观察视图：每种状态的字段集合精确到个位数，绝不增删。

    queued/running → {task_id, status}
    succeeded      → {task_id, status, result, responseMetadata}
    failed         → {task_id, status, error[, responseMetadata]}
    未知任务        → None（路由层 404）
    """
    task = (
        db.query(ParentMediaTask)
        .filter(
            ParentMediaTask.principal == principal,
            ParentMediaTask.task_id == task_id,
        )
        .first()
    )
    if task is None:
        return None

    base: Dict[str, Any] = {"task_id": task.task_id, "status": task.status}
    req = task.request_payload or {}
    metadata = task.response_metadata or task.receipt_payload
    if not response_metadata_is_complete(
        metadata,
        model=req.get("model"),
        policy_version=req.get("policyVersion", "smartbaby.parent-media@3"),
    ):
        metadata = None

    if task.status == "succeeded":
        # 成功必须带完整且绑定原 model 的元数据；
        # 观察为 failed 并省略 responseMetadata。
        if metadata is None or not isinstance(task.result_payload, dict):
            return {
                **base,
                "status": "failed",
                "error": {
                    "code": "RECEIPT_UNAVAILABLE",
                    "message": "Task finished without complete verifiable response metadata.",
                },
            }
        return {**base, "result": task.result_payload, "responseMetadata": metadata}
    if task.status == "failed":
        view: Dict[str, Any] = {
            **base,
            "error": {
                "code": task.error_code or "RENDER_FAILED",
                "message": task.error_message or "Rendering could not complete.",
            },
        }
        if metadata is not None:
            view["responseMetadata"] = metadata
        return view
    return base
