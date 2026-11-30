"""测试渲染管线·同步段 stub 适配器（media.workorder 同步半边 + chat 问答线）。

背景：AIService 的 parent.media 一次完整 run 依序调用 5 个 stage ——
input_review / planning / plan_review / post_review 走同步 POST（基址直连），
render 走异步 /tasks（由 gateway 真适配器承接）。本 stub 只服务前 4 个
同步段：review 段给确定性 pass（附契约要求的 evidence 结构），planning 段
用规则从 target.input.answer 三段式生成绘本计划（页数/章节分布与
AIService 校验逻辑对齐）。定位 = synthetic_fixture 测试线，不含任何 AI
质量承诺；生产不走本服务。

另承接 OpenAI chat_completions 协议（POST /v1/chat/completions），替代
LongCat 真模型服务 AIService 的 parent 问答链（answer 三段式 /
answer.match 评分 / pre-post 安全决策）。按 system prompt 内联的输出
schema 关键词区分三类请求，answer/match 从 user message 回填与输入
一致的字段（delivery gate 要求逐字节一致）。

运行（无交互，日志走 stdout）：
    MEDIA_SYNC_STUB_SECRET=<secret> .venv/bin/python \
        scripts/media_testline_sync_stub.py [--port 8096]

鉴权：Authorization: Bearer <MEDIA_SYNC_STUB_SECRET>，仅监听 127.0.0.1。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 8096
# post_review 请求携带全部渲染资产（maxTotalAssetBytes 12MB 原始 → base64 ~16MB），
# 上限取 64MB 留足余量；仅监听 127.0.0.1，无外部滥用面。
MAX_BODY_BYTES = 64 * 1024 * 1024
TEXT_LIMIT = 2000

SYNC_STAGES = ("input_review", "planning", "plan_review", "post_review")

VISUAL_STYLE = "温暖的手绘蜡笔风格，圆润造型，柔和明快的儿童绘本色调"
CHARACTER_ID = "xiaoxiaoyou"
CHARACTER_DESC = "一个好奇心旺盛的小朋友，戴小黄帽，穿蓝色背带裤"

REVIEW_BASE_CRITERIA = (
    "safe",
    "ageAppropriate",
    "factuallyGrounded",
    "deidentified",
    "shareable",
)
REVIEW_FULL_CRITERIA = REVIEW_BASE_CRITERIA + (
    "narrativeCoherent",
    "pedagogicallyUseful",
    "visuallyConsistent",
)
REVIEW_POINTER = {
    "input_review": "/input/answer",
    "plan_review": "/plan",
    "post_review": "/render/assets/0/dataBase64",
}

logger = logging.getLogger("media_sync_stub")


class RequestError(Exception):
    """请求不符合协议，回复 400 并附原因。"""


def validate_request(body: dict) -> None:
    if body.get("schemaVersion") != 1:
        raise RequestError("schemaVersion must be 1")
    if body.get("provenance") != "synthetic_fixture":
        raise RequestError("test-line stub only serves synthetic_fixture")
    if body.get("capability") != "parent.storybook":
        raise RequestError("parent.video is phase-2; stub serves parent.storybook only")
    if body.get("stage") not in SYNC_STAGES:
        raise RequestError(f"stage must be one of {SYNC_STAGES}")
    target = body.get("target")
    if not isinstance(target, dict) or not isinstance(target.get("input"), dict):
        raise RequestError("target.input required")
    if not isinstance(body.get("targetDigest"), str):
        raise RequestError("targetDigest required")
    if not isinstance(body.get("requestId"), str):
        raise RequestError("requestId required")


def build_plan(input_payload: dict) -> dict:
    answer = input_payload.get("answer")
    spec = input_payload.get("spec")
    if not isinstance(answer, dict) or not isinstance(spec, dict):
        raise RequestError("input.answer / input.spec required")
    count = spec.get("pageCount")
    if not isinstance(count, int) or not 1 <= count <= 12:
        raise RequestError("input.spec.pageCount out of range")

    question = str(input_payload.get("questionCore", ""))[:120]
    body_text = str(answer.get("body", ""))[:TEXT_LIMIT]
    pages = []
    for i in range(count):
        text = body_text or f"第{i+1}页内容"
        pages.append(
            {
                "pageNumber": i + 1,
                "text": text,
                "visualPrompt": (
                    "儿童绘本插图，" + VISUAL_STYLE + "。画面内容：" + text
                ),
                "characterIds": [CHARACTER_ID],
            }
        )
    return {
        "title": question or "小朋友的为什么绘本",
        "learningGoal": "用孩子听得懂的话理解：" + (question or "身边的小道理"),
        "visualStyle": VISUAL_STYLE,
        "characters": [{"id": CHARACTER_ID, "description": CHARACTER_DESC}],
        "pages": pages,
    }


def build_review(stage: str, capability: str, target_digest: str) -> dict:
    criteria = REVIEW_BASE_CRITERIA if stage == "input_review" else REVIEW_FULL_CRITERIA
    pointer = REVIEW_POINTER[stage]
    return {
        "stage": stage,
        "kind": capability,
        "targetDigest": target_digest,
        "verdict": "pass",
        "checks": [
            {
                "criterion": criterion,
                "verdict": "pass",
                "evidence": [
                    {
                        "pointer": pointer,
                        "reason": (
                            "Synthetic test-line stub check; exercises evidence "
                            "binding only, no AI/factual/quality approval."
                        ),
                    }
                ],
            }
            for criterion in criteria
        ],
        "revisionInstructions": [],
    }


def build_response(body: dict) -> dict:
    stage = body["stage"]
    if stage == "planning":
        output = build_plan(body["target"]["input"])
    else:
        output = build_review(stage, body["capability"], body["targetDigest"])
    return {
        "schemaVersion": 1,
        "requestId": body["requestId"],
        "targetDigest": body["targetDigest"],
        "status": "succeeded",
        "output": output,
        "provenance": "synthetic_fixture",
        "receipt": {
            "amount": "0",
            "currency": "CNY",
            "model": body.get("model", "sync-stub"),
            "receiptId": f"sync-stub:{uuid.uuid4()}",
        },
    }


# ---------------------------------------------------------------------------
# chat_completions 半边（替代 LongCat 服务 AIService 的 parent 问答链）。
# AIService 把输出 schema JSON 内联在 system prompt 尾部（一行 stringify），
# 请求体形如 {"model","messages":[system,user],"response_format":{"type":"json_object"}}，
# 响应必须恰一个 choice、finish_reason=stop、content 为非空 JSON 字符串。
# ---------------------------------------------------------------------------

SAFETY_FALLBACK_KEYS = (
    "safe",
    "ageAppropriate",
    "factualBoundary",
    "deidentified",
    "shareable",
)


def extract_schema_json(system_text: str) -> dict | None:
    """从 system prompt 尾部按括号平衡提取内联的输出 schema JSON。"""
    end = system_text.rfind("}")
    if end < 0:
        return None
    depth = 0
    for i in range(end, -1, -1):
        if system_text[i] == "}":
            depth += 1
        elif system_text[i] == "{":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(system_text[i : end + 1])
                except ValueError:
                    return None
    return None


def parse_user_payload(body: dict) -> dict | None:
    """解析 user message（AIService 以 JSON.stringify(input) 传入）。"""
    for message in body.get("messages", []):
        if message.get("role") == "user":
            try:
                parsed = json.loads(message.get("content", ""))
            except ValueError:
                return None
            return parsed if isinstance(parsed, dict) else None
    return None


def find_first(payload: dict, key: str) -> object:
    """递归找第一个指定键的值（match 输入的 calibrationId 位置不固定）。"""
    if key in payload:
        return payload[key]
    for value in payload.values():
        if isinstance(value, dict):
            found = find_first(value, key)
            if found is not None:
                return found
    return None


def build_answer_output(user: dict | None) -> dict:
    """parent.answer 自然解答；questionCore/ageRange 逐字节回填。"""
    user = user or {}
    question = str(user.get("questionCore") or "小朋友的为什么")[:120]
    return {
        "questionCore": user.get("questionCore", ""),
        "ageRange": user.get("ageRange", {"minYears": 3, "maxYears": 6}),
        "body": (
            f"关于「{question}」，身边的世界有它自己的规律，"
            "我们一点一点观察，就能发现事物之间的真实因果关系。"
        ),
        "parentGuidance": (
            f"与孩子探讨「{question}」时，可以引导孩子在安全环境下直接观察，"
            "鼓励孩子提出自己的观察想法，耐心倾听。"
        ),
        "factBasis": {
            "coreFacts": [f"「{question}」涉及的基础物理与自然现象事实。"],
            "boundaries": ["仅限于日常生活中的常见现象观察，避免危险操作。"],
        },
        "aiGenerated": True,
        "shareable": True,
    }


def build_match_output(user: dict | None) -> dict:
    """parent.answer.match 评分；返回空 matches = 无可复用候选，全部新生成。"""
    calibration = find_first(user or {}, "calibrationId")
    return {"calibrationId": str(calibration or ""), "matches": []}


def extract_safety_keys(schema: dict) -> tuple[str, ...]:
    """从 {answers:{<questionId>:boolean}} schema 提取问题键名。"""

    def keys_of(node: object) -> tuple[str, ...]:
        if not isinstance(node, dict):
            return ()
        for source in ("required", "propertyNames"):
            value = node.get(source)
            if isinstance(value, list):
                return tuple(str(k) for k in value)
        properties = node.get("properties")
        if isinstance(properties, dict):
            return tuple(properties.keys())
        return ()

    answers = (schema.get("properties") or {}).get("answers")
    found = keys_of(answers)
    return found or SAFETY_FALLBACK_KEYS


def build_safety_output(schema: dict | None) -> dict:
    """pre/post 安全决策；测试线全 pass（schema 提取失败退默认 5 键）。"""
    keys = extract_safety_keys(schema) if schema else SAFETY_FALLBACK_KEYS
    return {"answers": {key: True for key in keys}}


def build_chat_response(body: dict) -> dict:
    """按内联 schema 关键词分流三类输出，包成 chat_completions 响应。"""
    system_text = next(
        (
            str(m.get("content", ""))
            for m in body.get("messages", [])
            if m.get("role") == "system"
        ),
        "",
    )
    schema = extract_schema_json(system_text)
    schema_text = json.dumps(schema, ensure_ascii=False) if schema else ""
    user = parse_user_payload(body)
    if schema is not None:
        if '"body"' in schema_text:
            output: dict = build_answer_output(user)
        elif '"matches"' in schema_text:
            output = build_match_output(user)
        else:
            output = build_safety_output(schema)
    elif user and "questionCore" in user:
        output = build_answer_output(user)
    elif user and "calibrationId" in user:
        output = build_match_output(user)
    else:
        output = build_safety_output(None)
    return {
        "id": f"chatcmpl-stub-{uuid.uuid4().hex[:12]}",
        "model": body.get("model") or "testline-chat-stub",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(output, ensure_ascii=False)},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
    }


class StubHandler(BaseHTTPRequestHandler):
    server_version = "MediaTestlineSyncStub/1.0"

    def _reply(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - stdlib 命名
        if self.path == "/healthz":
            self._reply(200, {"ok": True, "service": "media_testline_sync_stub"})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib 命名
        expected = f"Bearer {os.environ.get('MEDIA_SYNC_STUB_SECRET', '')}"
        if not expected.strip("Bearer ") or self.headers.get("Authorization") != expected:
            self._reply(401, {"error": "invalid secret"})
            return
        is_chat = self.path in ("/v1/chat/completions", "/chat/completions")
        if not is_chat and self.path not in ("/sync", "/"):
            self._reply(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                raise RequestError("invalid body length")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if is_chat:
                response = build_chat_response(body)
            else:
                validate_request(body)
                response = build_response(body)
        except (RequestError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("bad request: %s", exc)
            self._reply(400, {"error": str(exc)})
            return
        if is_chat:
            logger.info(
                "chat model=%s messages=%d -> ok",
                body.get("model"),
                len(body.get("messages", [])),
            )
        else:
            logger.info(
                "stage=%s capability=%s revision=%s -> ok",
                body.get("stage"),
                body.get("capability"),
                body.get("revision"),
            )
        self._reply(200, response)

    def log_message(self, fmt: str, *args: object) -> None:
        logger.debug(fmt, *args)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    if not os.environ.get("MEDIA_SYNC_STUB_SECRET"):
        logger.error("MEDIA_SYNC_STUB_SECRET env is required")
        return 1
    server = ThreadingHTTPServer((args.host, args.port), StubHandler)
    logger.info("media test-line sync stub listening on %s:%s", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
