"""parent_media_tasks 表的认领与回写（契约 §3.2 的 SQL 实现）。

所有状态迁移都带 WHERE 守卫，保证：
- 防双抢：只有 queued 可被认领
- 终态不可变：succeeded/failed 之后任何 UPDATE 都不生效（rowcount=0）
"""

from __future__ import annotations

import re
import typing as t
from decimal import Decimal, InvalidOperation

from sqlalchemy import text
from sqlalchemy.orm import Session

# 契约 §3.2：错误码 ^[A-Z][A-Z0-9_]{0,79}$，message ≤2000 且无控制字符
ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,79}$")
ERROR_MESSAGE_MAX = 2000


def fetch_task(db: Session, ref: str) -> t.Optional[dict]:
    """按 task_id 读任务行（纯观察，无副作用）。"""
    row = db.execute(
        text(
            "SELECT task_id, status, capability, request_payload, result_payload,"
            " receipt_payload, response_metadata, error_code, error_message, ticket_message_id,"
            " created_at, updated_at, terminal_at"
            " FROM parent_media_tasks WHERE task_id = :ref"
        ),
        {"ref": ref},
    ).mappings().first()
    return dict(row) if row else None


def claim_task(db: Session, ref: str) -> bool:
    """认领：仅 queued → running。返回 False 表示已被抢/不存在/已终态。"""
    result = db.execute(
        text(
            "UPDATE parent_media_tasks SET status = 'running', updated_at = now()"
            " WHERE task_id = :ref AND status = 'queued'"
        ),
        {"ref": ref},
    )
    db.commit()
    return result.rowcount == 1


def mark_succeeded(
    db: Session, ref: str, result: dict, response_metadata: dict
) -> bool:
    """成功回写：仅 running → succeeded。终态后永不再变（契约铁律 1）。"""
    result = db.execute(
        text(
            "UPDATE parent_media_tasks SET status = 'succeeded',"
            " result_payload = :result, response_metadata = :response_metadata,"
            " receipt_payload = :response_metadata,"
            " terminal_at = now(), updated_at = now()"
            " WHERE task_id = :ref AND status = 'running'"
        ),
        {
            "ref": ref,
            "result": _json_param(result),
            "response_metadata": _json_param(response_metadata),
        },
    )
    db.commit()
    return result.rowcount == 1


def mark_failed(db: Session, ref: str, code: str, message: str) -> bool:
    """失败回写：若元数据可知则写 response_metadata。"""
    validate_error(code, message)
    task = fetch_task(db, ref)
    if task is None or task["status"] != "running":
        return False
    meta = None
    try:
        meta = build_receipt(task["request_payload"], ref)
    except (KeyError, TypeError, ValueError):
        pass
    result = db.execute(
        text(
            "UPDATE parent_media_tasks SET status = 'failed',"
            " error_code = :code, error_message = :msg, response_metadata = :meta,"
            " receipt_payload = :meta,"
            " terminal_at = now(), updated_at = now()"
            " WHERE task_id = :ref AND status = 'running'"
        ),
        {
            "ref": ref,
            "code": code,
            "msg": message,
            "meta": _json_param(meta) if meta is not None else None,
        },
    )
    db.commit()
    return result.rowcount == 1


_RESPONSE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._/-]{0,159}$")


def build_response_metadata(request_payload: dict, ref: str) -> dict:
    """构建契约响应元数据：model 与票面一致，responseId 满足合法 key 模式。"""
    if not isinstance(request_payload, dict):
        raise ValueError("request_payload 必须是字典")
    model = request_payload.get("model")
    if not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise ValueError("票面缺少合法 model")
    response_id = f"gemini:{ref}"
    if not _RESPONSE_ID_RE.match(response_id):
        raise ValueError(f"responseId 不符合契约规范: {response_id}")
    return {
        "model": model,
        "responseId": response_id,
    }


def build_receipt(request_payload: dict, ref: str) -> dict:
    """仅允许测试线（synthetic_fixture）在失败回写时生成回执元数据。"""
    if (
        not isinstance(request_payload, dict)
        or request_payload.get("provenance") != "synthetic_fixture"
    ):
        raise ValueError(
            "本工具仅处理测试线（synthetic_fixture）工单，正式线路请走对应 adapter"
        )
    return build_response_metadata(request_payload, ref)


# chat 工单能力前缀（与 src/services/chat_bridge_service.py 的 CHAT_CAPABILITIES 对齐；
# agent/ 目录保持独立可运行，不 import src/）
CHAT_CAPABILITY_PREFIX = "chat."


def build_chat_receipt(request_payload: dict, ref: str) -> dict:
    """chat 工单元数据构建别名。"""
    if (
        not isinstance(request_payload, dict)
        or not isinstance(request_payload.get("capability"), str)
        or not request_payload["capability"].startswith(CHAT_CAPABILITY_PREFIX)
    ):
        raise ValueError("本工具仅处理 chat.* 能力工单")
    return build_response_metadata(request_payload, ref)




def validate_error(code: str, message: str) -> None:
    """fail 子命令的入参预检（与 mark_failed 同规则，供 CLI 提前报错）。"""
    if not ERROR_CODE_RE.match(code):
        raise ValueError(f"error code 不符契约模式: {code!r}")
    if len(message) > ERROR_MESSAGE_MAX or any(ord(c) < 32 for c in message):
        raise ValueError("error message 超长或含控制字符")


def _json_param(value: dict) -> str:
    """JSONB 参数统一走 JSON 字符串（psycopg2 自动 cast JSONB 列）。"""
    import json

    return json.dumps(value, ensure_ascii=False)
