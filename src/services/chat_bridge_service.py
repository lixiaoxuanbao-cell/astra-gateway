"""
测试渲染管线 v4.1 · chat 桥接服务层。

把 AIService 的两类同步推理调用桥接到 Agent（Antigravity / Gemini）：
1. chat_completions 路线（answer / match / pre / post）→ /v1/chat/completions
2. 媒体同步段（input_review / planning / plan_review）→ /sync

桥接生命周期：建 chat 工单（parent_media_tasks）→ 写工单票（daemon 注入 Agent）
→ 调用方挂起轮询 → Agent 经 media_cli reply 回写文本 → 原路返回。

网关不理解业务语义：prompt / instructions 全部来自上游请求，原样搬运；
桥接只负责工单生命周期、幂等绑定、超时与协议形状。
"""

import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.core.logging_config import get_logger
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask, new_task_id
from src.models.received_message import ReceivedMessage
from src.services.parent_media_contracts import (
    ParentMediaSyncRequest,
    ParentMediaSyncRequestV4,
    RenderInputV4,
    RenderLimits,
    RenderPlan,
    RenderPlanV4,
    check_capability_consistency_v4,
    digest_of,
    legacy_digest_of,
    response_metadata_is_complete,
)

logger = get_logger(__name__)

CHAT_WORKORDER_BIZ = "chat.workorder.v1"
CHAT_TICKET_MESSAGE_TYPE = "chat_workorder"  # String(16) 上限内
CHAT_TICKET_SENDER = "svc_chat"
CHAT_CAPABILITY_COMPLETION = "chat.completion"
CHAT_CAPABILITY_SYNC = "chat.sync_stage"
CHAT_CAPABILITIES = (CHAT_CAPABILITY_COMPLETION, CHAT_CAPABILITY_SYNC)
SYNC_STAGES = ("input_review", "planning", "plan_review", "post_review")
SYNC_PROVENANCE = ("real", "synthetic_fixture")
V4_POLICY_VERSIONS = (
    "smartbaby.parent-media@4",
    "smartbaby.parent-media@5",
    "smartbaby.parent-media@6",
)

DEFAULT_TIMEOUT_SECONDS = 420
MIN_TIMEOUT_SECONDS = 30
MAX_TIMEOUT_SECONDS = 580
POLL_INTERVAL_SECONDS = 2.0


class ChatBridgeConfigError(Exception):
    """桥接未配置（缺 secret 由路由层判定，这里只管数值边界）。"""


@dataclass(frozen=True)
class ChatBridgeConfig:
    """chat 桥接配置（env 驱动，票路由与媒体线共用同一消费者）。"""

    principal: str
    ticket_consumer_id: str
    ticket_bot_id: str
    timeout_seconds: float
    poll_interval_seconds: float

    @classmethod
    def from_env(cls) -> "ChatBridgeConfig":
        try:
            timeout = float(
                os.environ.get("CHAT_BRIDGE_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
            )
        except ValueError as exc:
            raise ChatBridgeConfigError(
                "CHAT_BRIDGE_TIMEOUT_SECONDS must be numeric"
            ) from exc
        timeout = min(max(timeout, MIN_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS)
        try:
            interval = float(
                os.environ.get("CHAT_BRIDGE_POLL_INTERVAL", POLL_INTERVAL_SECONDS)
            )
        except ValueError as exc:
            raise ChatBridgeConfigError(
                "CHAT_BRIDGE_POLL_INTERVAL must be numeric"
            ) from exc
        return cls(
            principal=os.environ.get("PARENT_MEDIA_PRINCIPAL", "aiservice"),
            ticket_consumer_id=os.environ.get(
                "PARENT_MEDIA_TICKET_CONSUMER_ID", "antigravity"
            ),
            ticket_bot_id=os.environ.get("PARENT_MEDIA_TICKET_BOT_ID", "ops"),
            timeout_seconds=timeout,
            poll_interval_seconds=interval,
        )


class TicketRoutingError(Exception):
    """工单票路由失效（consumer 不存在/未配置）—— 503，fail fast 不入库。"""


class ChatBridgeValidationError(Exception):
    """请求不符合桥接协议 —— 400/422，不产生任务。"""


class ChatBridgeConflictError(Exception):
    """同 idempotency_key 绑定了不同 payload —— 409，原任务不动。"""


def build_chat_workorder_content(
    task_id: str,
    capability: str,
    model: str,
    brief: str,
    specs: Dict[str, Any],
) -> Dict[str, Any]:
    """中性 chat 工单信封：业务字段齐全，标识不带意图。"""
    return {
        "biz": CHAT_WORKORDER_BIZ,
        "ref": task_id,
        "work": capability,
        "model": model,
        "brief": brief,
        "specs": specs,
    }


def _legacy_request_payload(
    capability: str,
    model: str,
    specs: Dict[str, Any],
    stage: Optional[str],
    provenance: str,
    currency: str = "CNY",
    raw_request: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """任务内部请求体（worker 路由/回执所需字段）。

    历史任务的 request_digest 是对**这个**映射体做 json.dumps(sort_keys) 得到的，
    因此保留原映射逻辑仅用于重放存量任务的摘要核对；新任务的 identity 改由
    完整原始请求（wire）决定，见 _wire_identity。
    """
    limits = {"maxAmount": "0", "currency": currency}
    if raw_request and isinstance(raw_request.get("limits"), dict):
        limits = dict(raw_request["limits"])
        if "maxAmount" not in limits:
            limits["maxAmount"] = "0"
        if "currency" not in limits:
            limits["currency"] = currency

    payload: Dict[str, Any] = {
        "schemaVersion": 1,
        "capability": capability,
        "stage": stage,
        "model": model,
        "provenance": provenance,
        "limits": limits,
        "specs": specs,
    }
    if raw_request:
        for field in (
            "requestId",
            "targetDigest",
            "policyVersion",
            "promptVersion",
            "revisionInstructions",
            "instructions",
            "target",
        ):
            if field in raw_request:
                payload[field] = raw_request[field]
    return payload


# 传输层字段：不属于业务 payload，不参与 identity（否则同一工单的
# 异步确认 / 504 后兼容同步重发会被误判为不同 payload）。
_TRANSPORT_ONLY_FIELDS = ("async",)

IDENTITY_VERSION = 2


def resolve_idempotency_key(
    header_key: Optional[str], body_key: Optional[str], request_id: Optional[str]
) -> Optional[str]:
    """请求头与 body 的幂等 key 必须一致；任何一个缺失才回落到另一个。"""
    if header_key and body_key and header_key != body_key:
        raise ChatBridgeValidationError(
            "X-Idempotency-Key header does not match body idempotency_key"
        )
    key = header_key or body_key
    if key:
        return key
    if request_id:
        return f"sync:{request_id}"
    return None


def _wire_identity(
    capability: str,
    model: str,
    specs: Dict[str, Any],
    raw_request: Optional[Dict[str, Any]],
    idempotency_key: str,
) -> Dict[str, Any]:
    """完整原始请求（含原 capability / revision / limits / target …）。

    - sync：原 wire 体去掉传输字段，idempotency_key 规范化为生效 key；
    - completion：{capability, model, request|specs, idempotency_key}。
    """
    if capability == CHAT_CAPABILITY_SYNC and raw_request is not None:
        wire = {k: v for k, v in raw_request.items() if k not in _TRANSPORT_ONLY_FIELDS}
        wire["idempotency_key"] = idempotency_key
        return wire
    return {
        "capability": capability,
        "model": model,
        "request": raw_request if raw_request is not None else specs,
        "idempotency_key": idempotency_key,
    }


def _binding_matches(
    task: ParentMediaTask,
    wire: Dict[str, Any],
    digest: str,
    legacy_digest_factory,
) -> bool:
    """已存在绑定与本次请求是否同一 payload。

    新任务（payload 含 wire）：RFC 8785 摘要精确比对，并校验已存 wire 同构。
    历史任务（无 wire）：用其当时的映射体 + 旧摘要算法重放校验，只读不改写。
    """
    stored = task.request_payload or {}
    if "wire" in stored:
        return task.request_digest == digest
    try:
        return task.request_digest == legacy_digest_factory()
    except (ValueError, TypeError):
        return False


def submit_chat_task(
    db: Session,
    config: ChatBridgeConfig,
    *,
    capability: str,
    model: str,
    brief: str,
    specs: Dict[str, Any],
    stage: Optional[str] = None,
    provenance: str = "real",
    currency: str = "CNY",
    idempotency_key: Optional[str] = None,
    raw_request: Optional[Dict[str, Any]] = None,
) -> Tuple[ParentMediaTask, bool]:
    """提交一个 chat 工单并处理幂等绑定。

    顺序（保持与 render 一致）：结构校验 → 历史/既有绑定重放或 409 → 新任务准入
    → 票路由校验 → 任务+工单票原子落库。

    Returns:
        (task, created)：created=False 表示幂等命中已有绑定
        （含已完成任务的重放，返回已有任务不重复派单）。

    Raises:
        ChatBridgeValidationError / ChatBridgeConflictError / TicketRoutingError
    """
    if capability not in CHAT_CAPABILITIES:
        raise ChatBridgeValidationError(f"unsupported chat capability: {capability}")
    if provenance not in SYNC_PROVENANCE:
        raise ChatBridgeValidationError(f"unsupported provenance: {provenance}")

    body_key = raw_request.get("idempotency_key") if raw_request else None
    request_id = raw_request.get("requestId") if raw_request else None
    idempotency_key = resolve_idempotency_key(
        idempotency_key,
        str(body_key) if body_key else None,
        str(request_id) if request_id else None,
    )
    if not idempotency_key:
        idempotency_key = f"chat_{uuid.uuid4().hex}"

    wire = _wire_identity(capability, model, specs, raw_request, idempotency_key)
    try:
        digest = digest_of(wire)
    except ValueError as exc:
        raise ChatBridgeValidationError(
            f"request is not canonical JSON: {exc}"
        ) from exc

    def _legacy_digest() -> str:
        return legacy_digest_of(
            _legacy_request_payload(
                capability,
                model,
                specs,
                stage,
                provenance,
                currency=currency,
                raw_request=raw_request,
            )
        )

    def _lookup() -> Optional[ParentMediaTask]:
        return (
            db.query(ParentMediaTask)
            .filter(
                ParentMediaTask.principal == config.principal,
                ParentMediaTask.idempotency_key == idempotency_key,
            )
            .first()
        )

    def _replay_or_conflict(existing: ParentMediaTask) -> ParentMediaTask:
        if existing.capability != capability or not _binding_matches(
            existing, wire, digest, _legacy_digest
        ):
            raise ChatBridgeConflictError(
                "idempotency_key already bound to a different payload"
            )
        logger.info(
            f"chat-bridge idempotent replay: key={idempotency_key} "
            f"task={existing.task_id} status={existing.status}"
        )
        return existing

    # 1. 快路径：幂等检查 (principal, idempotency_key) —— 先于新任务准入
    existing = _lookup()
    if existing is not None:
        return _replay_or_conflict(existing), False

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

    payload = _legacy_request_payload(
        capability,
        model,
        specs,
        stage,
        provenance,
        currency=currency,
        raw_request=raw_request,
    )
    # 完整原始请求随任务持久化：重启后可恢复，也是重放判定的唯一依据
    payload["wire"] = wire
    payload["identityVersion"] = IDENTITY_VERSION

    # 3. 任务 + 工单票同事务落库（唯一约束兜底并发同 key 提交）
    task_id = new_task_id()
    task = ParentMediaTask(
        task_id=task_id,
        principal=config.principal,
        idempotency_key=idempotency_key,
        request_digest=digest,
        status="queued",
        capability=capability,
        request_payload=payload,
    )
    ticket = ReceivedMessage(
        message_id=f"cwt_{uuid.uuid4().hex}",
        consumer_id=config.ticket_consumer_id,
        bot_id=config.ticket_bot_id,
        message_type=CHAT_TICKET_MESSAGE_TYPE,
        content=build_chat_workorder_content(task_id, capability, model, brief, specs),
        sender_id=CHAT_TICKET_SENDER,
        status="pending",
    )
    db.add(task)
    db.add(ticket)
    try:
        db.flush()
        task.ticket_message_id = ticket.message_id
        db.commit()
    except IntegrityError:
        db.rollback()
        winner = _lookup()
        if winner is None:
            raise
        return _replay_or_conflict(winner), False
    except Exception:
        db.rollback()
        raise

    logger.info(
        f"chat-bridge task submitted: task={task_id} capability={capability} "
        f"ticket={ticket.message_id} consumer={config.ticket_consumer_id}"
    )
    return task, True


async def await_chat_task(
    db: Session,
    config: ChatBridgeConfig,
    task_id: str,
) -> Dict[str, Any]:
    """挂起轮询直到终态或超时。

    Returns:
        {outcome: succeeded|failed|timeout, task_id, status, result?, error?}
    """
    deadline = time.monotonic() + config.timeout_seconds
    while True:
        db.expire_all()
        task = (
            db.query(ParentMediaTask)
            .filter(
                ParentMediaTask.principal == config.principal,
                ParentMediaTask.task_id == task_id,
            )
            .first()
        )
        if task is None:
            db.rollback()
            return {"outcome": "timeout", "task_id": task_id, "status": "missing"}
        status = task.status
        result_payload = task.result_payload
        error_code = task.error_code
        error_message = task.error_message
        db.rollback()
        if status == "succeeded":
            return {
                "outcome": "succeeded",
                "task_id": task_id,
                "status": "succeeded",
                "result": result_payload,
            }
        if status == "failed":
            return {
                "outcome": "failed",
                "task_id": task_id,
                "status": "failed",
                "error": {
                    "code": error_code or "CHAT_FAILED",
                    "message": error_message or "Chat workorder failed.",
                },
            }
        if time.monotonic() >= deadline:
            return {"outcome": "timeout", "task_id": task_id, "status": status}
        await asyncio.sleep(config.poll_interval_seconds)


def messages_brief(messages: List[Dict[str, Any]], limit: int = 60) -> str:
    """取最后一条用户消息开头作简报（仅展示用，不含意图语义）。"""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = str(message.get("content", ""))[:limit]
            return content
    return ""


def validate_sync_request(body: Dict[str, Any], *, admit: bool = True) -> str:
    """严格校验 /sync 信封（AIService ParentMediaGatewayRequest @3 的镜像）。

    - 字段精确（严格按当前契约校验字段，未知或不符字段一律拒绝）；
    - target 形状与 stage 绑定：{input} / {input,plan} / {input,plan,render,probeEvidence}；
    - targetDigest 必须等于 RFC 8785 canonical(target) 的 sha256。

    admit 参数保留调用兼容；合法绘本和视频均可提交，其他能力由严格模型拒绝。

    Returns:
        stage

    Raises:
        ChatBridgeValidationError
    """
    if not isinstance(body, dict):
        raise ChatBridgeValidationError("request body must be a JSON object")
    try:
        request: Union[ParentMediaSyncRequest, ParentMediaSyncRequestV4]
        if body.get("policyVersion") in V4_POLICY_VERSIONS:
            request = ParentMediaSyncRequestV4.model_validate(body)
        else:
            # The frozen @3 literal also rejects missing/unknown versions.
            request = ParentMediaSyncRequest.model_validate(body)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise ChatBridgeValidationError(
            f"invalid {'@4' if body.get('policyVersion') in V4_POLICY_VERSIONS else '@3'} sync request at {loc or '<root>'}: {first.get('msg', 'invalid')}"
        ) from exc
    # strict 模型保证校验后的值与调用方原值同构；摘要对原 target 求
    try:
        computed_digest = digest_of(body["target"])
    except ValueError as exc:
        raise ChatBridgeValidationError(f"target is not canonical JSON: {exc}") from exc
    if computed_digest != request.targetDigest:
        raise ChatBridgeValidationError(
            "targetDigest does not match canonical sha256 of target"
        )
    return request.stage


def build_sync_specs(body: Dict[str, Any], stage: str) -> Dict[str, Any]:
    """同步段工单 specs：上游 instructions 原样搬运，桥接不造 prompt。"""
    target = body["target"]
    specs: Dict[str, Any] = {
        "stage": stage,
        "instructions": body["instructions"],
        "promptVersion": body.get("promptVersion", ""),
        "policyVersion": body.get("policyVersion", ""),
        "targetDigest": body.get("targetDigest", ""),
        "input": target["input"],
        "questionCore": target["input"].get("questionCore", ""),
        "ageRange": target["input"].get("ageRange", {}),
        "revisionInstructions": body.get("revisionInstructions", []),
        "outputContract": (
            "仅输出一个 JSON 对象（无 markdown 代码围栏、无解释文字），"
            "形状严格遵循 instructions 中的类型定义。"
        ),
    }
    if stage in ("plan_review", "post_review"):
        specs["plan"] = target["plan"]
    if stage == "post_review":
        if "render" in target:
            specs["render"] = target["render"]
        if "probeEvidence" in target:
            specs["probeEvidence"] = target["probeEvidence"]
    return specs


def parse_stage_output(
    stage: str,
    content: str,
    spec: Optional[Dict[str, Any]] = None,
    target: Optional[Dict[str, Any]] = None,
    expected_target_digest: Optional[str] = None,
    capability: str = "parent.storybook",
    policy_version: str = "smartbaby.parent-media@3",
    limits: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """解析并形状校验 Agent 回写的阶段输出。

    expected_target_digest：review 自身的 targetDigest 必须绑定实际请求；
    capability：review.kind 必须等于原请求 capability。

    Returns:
        (output, None) 或 (None, error)
    """
    if spec is None and target and isinstance(target.get("input"), dict):
        spec = target["input"].get("spec")
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        return None, f"stage output is not valid JSON: {exc}"
    if not isinstance(parsed, dict):
        return None, "stage output must be a JSON object"
    if stage == "planning":
        try:
            plan: Union[RenderPlan, RenderPlanV4]
            if policy_version in V4_POLICY_VERSIONS:
                plan = RenderPlanV4.model_validate(parsed)
                if target is None or limits is None:
                    raise ValueError(
                        "@4 planning validation requires original target and limits"
                    )
                accepted = RenderInputV4.model_validate(target["input"])
                check_capability_consistency_v4(
                    capability, accepted.spec, plan, RenderLimits.model_validate(limits)
                )
            else:
                plan = RenderPlan.model_validate(parsed)
        except Exception as exc:
            return None, f"planning output invalid: {exc}"
        if spec and "pageCount" in spec:
            if len(plan.pages or []) != spec["pageCount"]:
                return (
                    None,
                    f"pages length {len(plan.pages or [])} does not match spec.pageCount {spec['pageCount']}",
                )
        elif spec and "minPageCount" in spec and "maxPageCount" in spec:
            page_len = len(plan.pages or [])
            if not (spec["minPageCount"] <= page_len <= spec["maxPageCount"]):
                return (
                    None,
                    f"pages length {page_len} outside spec bounds {spec['minPageCount']}..{spec['maxPageCount']}",
                )
        if (
            policy_version == "smartbaby.parent-media@3"
            and spec
            and "sceneCount" in spec
        ):
            scenes = plan.scenes or []
            if (
                plan.pages is not None
                or len(scenes) != spec["sceneCount"]
                or sum(scene.durationMs for scene in scenes) != spec["durationMs"]
            ):
                return None, "video scenes must match sceneCount and durationMs"
            for scene in scenes:
                for flag, field in (
                    ("narration", "narration"),
                    ("subtitles", "subtitle"),
                ):
                    value = getattr(scene, field)
                    if (spec[flag] and not value.strip()) or (
                        not spec[flag] and value != ""
                    ):
                        return (
                            None,
                            "video narration/subtitles must match explicit spec",
                        )
        return plan.model_dump(mode="json", exclude_none=True), None

    # review 阶段：ParentMediaReview 形状
    for key in (
        "stage",
        "kind",
        "targetDigest",
        "verdict",
        "checks",
        "revisionInstructions",
    ):
        if key not in parsed:
            return None, f"review output missing field: {key}"
    if parsed.get("stage") != stage:
        return (
            None,
            f"review stage mismatch: expected {stage}, got {parsed.get('stage')}",
        )
    if parsed.get("kind") != capability:
        return (
            None,
            f"review kind mismatch: expected {capability}, got {parsed.get('kind')}",
        )
    if (
        expected_target_digest is not None
        and parsed.get("targetDigest") != expected_target_digest
    ):
        return None, "review targetDigest does not match the request targetDigest"
    verdict = parsed.get("verdict")
    if verdict not in ("pass", "revise", "block", "uncertain"):
        return None, f"invalid verdict: {verdict}"
    checks = parsed.get("checks")
    if not isinstance(checks, list) or not checks:
        return None, "review checks must be a non-empty array"
    for check in checks:
        if not isinstance(check, dict):
            return None, "each check must be an object"
        for ck_key in ("criterion", "verdict", "evidence"):
            if ck_key not in check:
                return None, f"check missing field: {ck_key}"
        if check.get("verdict") not in ("pass", "revise", "block", "uncertain"):
            return None, f"check invalid verdict: {check.get('verdict')}"
        evidence = check.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            return None, "check evidence must be a non-empty array"
        for ev in evidence:
            if not isinstance(ev, dict) or "pointer" not in ev or "reason" not in ev:
                return None, "evidence must contain pointer and reason"
    revision_instructions = parsed.get("revisionInstructions")
    if not isinstance(revision_instructions, list):
        return None, "revisionInstructions must be an array"
    if verdict == "pass" and len(revision_instructions) != 0:
        return None, "pass verdict must have empty revisionInstructions"
    if verdict == "revise" and len(revision_instructions) == 0:
        return None, "revise verdict must have non-empty revisionInstructions"
    rank_order = ["pass", "revise", "uncertain", "block"]
    strongest_idx = max(rank_order.index(c["verdict"]) for c in checks)
    expected_aggregate = rank_order[strongest_idx]
    if verdict != expected_aggregate:
        return (
            None,
            f"aggregate verdict '{verdict}' does not match strongest check '{expected_aggregate}'",
        )
    return parsed, None


def _known_metadata(
    task: ParentMediaTask, req_payload: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """只返回**已持久化且完整、且绑定原请求 model** 的响应元数据。

    不存在 / 残缺 / 与原请求不一致 → None。
    """
    metadata = task.response_metadata or task.receipt_payload
    if response_metadata_is_complete(
        metadata,
        model=req_payload.get("model"),
        policy_version=req_payload.get("policyVersion", "smartbaby.parent-media@3"),
    ):
        return {
            "model": metadata["model"],
            "responseId": metadata.get("responseId") or metadata.get("receiptId"),
        }
    return None


_known_receipt = _known_metadata


def _failed_envelope(
    req_payload: Dict[str, Any], metadata: Dict[str, Any]
) -> Dict[str, Any]:
    """sync 失败 envelope（仅在元数据完整已知时使用）：status=failed，output=null。"""
    return {
        "schemaVersion": 1,
        "requestId": req_payload.get("requestId", ""),
        "targetDigest": req_payload.get("targetDigest", ""),
        "status": "failed",
        "output": None,
        "provenance": req_payload.get("provenance", "real"),
        "responseMetadata": metadata,
    }


def get_chat_task_view(
    db: Session,
    principal: str,
    task_id: str,
) -> Optional[Dict[str, Any]]:
    """契约化只读观察视图（纯读，不派单、不修复、不重试上游、不计费）：

    - queued/running: {task_id, status, capability}
    - succeeded (chat.completion): {..., model, content, content_chars, result, responseMetadata}
    - succeeded (chat.sync_stage): {task_id, status, capability, stage, output,
      content_chars, result, responseMetadata}；外层 output/responseMetadata 与 result 内严格相同
    - failed: {task_id, status, capability, error[, responseMetadata, result]}；
      result 仅在元数据完整已知时出现，且为同样绑定的失败 envelope
    - 元数据未知时省略 responseMetadata/result；已 succeeded 但没有可验证
      元数据的任务观察为 failed(RECEIPT_UNAVAILABLE)
    - 未知任务 / 其他 principal 的任务: None（404）

    视图是已持久化终态的确定性投影：同一终态行任何时候读到的视图完全一致。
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

    req_payload = task.request_payload or {}
    view: Dict[str, Any] = {
        "task_id": task.task_id,
        "status": task.status,
        "capability": task.capability,
    }
    if task.status in ("queued", "running"):
        return view

    metadata = _known_metadata(task, req_payload)
    is_sync = task.capability == CHAT_CAPABILITY_SYNC

    def _as_failed(code: str, message: str) -> Dict[str, Any]:
        failed: Dict[str, Any] = {
            "task_id": task.task_id,
            "status": "failed",
            "capability": task.capability,
            "error": {"code": code, "message": message},
        }
        if metadata is not None:
            failed["responseMetadata"] = metadata
            if is_sync:
                failed["result"] = _failed_envelope(req_payload, metadata)
        return failed

    if task.status == "failed":
        return _as_failed(
            task.error_code or "CHAT_FAILED",
            task.error_message or "Chat workorder failed.",
        )

    if task.status != "succeeded":
        return view

    # --- succeeded ---
    result_data = task.result_payload or {}
    content = str(result_data.get("content", ""))
    model = req_payload.get("model", "")

    if metadata is None:
        return _as_failed(
            "RECEIPT_UNAVAILABLE",
            "Task finished without complete verifiable response metadata.",
        )

    if task.capability == CHAT_CAPABILITY_COMPLETION:
        created_ts = (
            int(task.created_at.timestamp()) if task.created_at else int(time.time())
        )
        view["model"] = model
        view["content"] = content
        view["content_chars"] = len(content)
        view["result"] = {
            "id": f"chatcmpl-{task.task_id}",
            "object": "chat.completion",
            "created": created_ts,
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
        view["responseMetadata"] = metadata
        return view

    if is_sync:
        stage = req_payload.get("stage", "")
        wire = req_payload.get("wire") or {}
        target_input = (req_payload.get("target") or {}).get("input") or {}
        parsed, error = parse_stage_output(
            stage,
            content,
            spec=target_input.get("spec"),
            expected_target_digest=req_payload.get("targetDigest") or None,
            capability=wire.get("capability", "parent.storybook"),
            policy_version=wire.get("policyVersion", "smartbaby.parent-media@3"),
            target=req_payload.get("target"),
            limits=wire.get("limits"),
        )
        if parsed is None:
            return _as_failed(
                "OUTPUT_VALIDATION_FAILED", error or "stage output failed validation"
            )
        view["stage"] = stage
        view["output"] = parsed
        view["content_chars"] = len(content)
        result_envelope = {
            "schemaVersion": 1,
            "requestId": req_payload.get("requestId", ""),
            "targetDigest": req_payload.get("targetDigest", ""),
            "status": "succeeded",
            "output": parsed,
            "provenance": req_payload.get("provenance", "real"),
            "responseMetadata": metadata,
        }
        view["result"] = result_envelope
        view["responseMetadata"] = metadata
        return view

    view["result"] = result_data
    view["content_chars"] = len(content)
    view["responseMetadata"] = metadata
    return view
