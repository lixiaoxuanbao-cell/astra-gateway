#!/usr/bin/env python
"""媒体工单 CLI —— antigravity 消费者（Agent）的接单回写工具。

按契约 docs/design/parent_media_workorder_contract_20261007.md §3 执行：

    show     查看任务当前状态
    claim    认领（queued → running，防双抢）并输出完整工单
    succeed  校验 page_N 图片或 video.mp4 并回写 succeeded + receipt（媒体工单）
    reply    chat 工单回写生成文本（UTF-8 文件，纯文本/纯 JSON）
    fail     回写 failed + error（code 大写蛇形，message 简短无凭证）

用法（宿主机 gateway venv）：
    <PROJECT_ROOT>/.venv/bin/python \
        <PROJECT_ROOT>/agent/media_worker/media_cli.py claim --ref pmt_xxx

输出一律 JSON（stdout），ok=false 时退出码 1。全程无交互、不读 stdin。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from typing import NoReturn

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from agent.media_worker import assets as assets_mod  # noqa: E402
from agent.media_worker import store as store_mod  # noqa: E402


def _load_repo_env() -> None:
    """读仓库 .env（已存在的真实环境变量优先，不覆盖）。"""
    env_file = REPO_ROOT / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"'))


def _emit(payload: dict, ok: bool) -> NoReturn:
    payload = {"ok": ok, **payload}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    sys.exit(0 if ok else 1)


def _session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    _load_repo_env()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        _emit({"reason": "DATABASE_URL 未配置"}, ok=False)
    engine = create_engine(database_url)
    return Session(engine)


def _workorder_digest(task: dict) -> dict:
    """claim 成功后给渲染方的完整工单视图（票面 specs 全量）。"""
    request = task["request_payload"]
    payload_json = json.dumps(request, ensure_ascii=False)
    if len(payload_json) > 4000:
        return {
            "ref": task["task_id"],
            "status": task["status"],
            "hint": "工单过大，请直接读 request_payload",
            "request_payload": request,
        }
    return {"ref": task["task_id"], "status": task["status"], "request_payload": request}


def cmd_show(args: argparse.Namespace) -> None:
    db = _session()
    try:
        task = store_mod.fetch_task(db, args.ref)
        if task is None:
            _emit({"reason": f"任务不存在: {args.ref}"}, ok=False)
        _emit({"task": _public_task(task)}, ok=True)
    finally:
        db.close()


def cmd_claim(args: argparse.Namespace) -> None:
    db = _session()
    try:
        claimed = store_mod.claim_task(db, args.ref)
        task = store_mod.fetch_task(db, args.ref)
        if task is None:
            _emit({"reason": f"任务不存在: {args.ref}"}, ok=False)
        if not claimed:
            _emit(
                {
                    "claimed": False,
                    "status": task["status"],
                    "reason": "任务已被认领或已终态，不要重复处理",
                },
                ok=True,
            )
        _emit({"claimed": True, **_workorder_digest(task)}, ok=True)
    finally:
        db.close()


def cmd_succeed(args: argparse.Namespace) -> None:
    db = _session()
    try:
        task = store_mod.fetch_task(db, args.ref)
        if task is None:
            _emit({"reason": f"任务不存在: {args.ref}"}, ok=False)
        if task["status"] != "running":
            _emit(
                {"reason": f"任务状态 {task['status']} 不可回写（须先 claim 到 running）"},
                ok=False,
            )
        if str(task["capability"]).startswith(store_mod.CHAT_CAPABILITY_PREFIX):
            _emit(
                {"reason": "chat 工单请用 reply 子命令回写文本，不接受图片资产"},
                ok=False,
            )
        try:
            receipt = store_mod.build_response_metadata(task["request_payload"], args.ref)
            result, total_bytes = assets_mod.build_result(
                args.assets_dir, task["request_payload"]
            )
        except (assets_mod.AssetError, ValueError) as exc:
            _emit({"reason": f"资产校验未过: {exc}"}, ok=False)
        written = store_mod.mark_succeeded(db, args.ref, result, receipt)
        if not written:
            _emit({"reason": "回写未生效（状态已非 running，可能被并发抢先）"}, ok=False)
        _emit(
            {
                "ref": args.ref,
                "status": "succeeded",
                **(
                    {"pages": len(result["assets"])}
                    if task["capability"] == "parent.storybook"
                    else {"video": True}
                ),
                "total_bytes": total_bytes,
                "responseId": receipt.get("responseId") or receipt.get("receiptId"),
                "receiptId": receipt.get("receiptId") or receipt.get("responseId"),
            },
            ok=True,
        )
    finally:
        db.close()


CONTENT_MAX_BYTES = 65536


def load_reply_content(path: str) -> str:
    """读 chat 回写文本：UTF-8、非空、≤64KB、无 NUL/裸控制字符。"""
    raw = pathlib.Path(path).read_bytes()
    if not raw or len(raw) > CONTENT_MAX_BYTES:
        raise ValueError(f"内容文件须为 1..{CONTENT_MAX_BYTES} 字节")
    text = raw.decode("utf-8")
    if "\x00" in text or any(ord(c) < 32 and c not in "\n\t\r" for c in text):
        raise ValueError("内容含非法控制字符")
    if not text.strip():
        raise ValueError("内容不能为空白")
    return text


def cmd_reply(args: argparse.Namespace) -> None:
    db = _session()
    try:
        task = store_mod.fetch_task(db, args.ref)
        if task is None:
            _emit({"reason": f"任务不存在: {args.ref}"}, ok=False)
        if task["status"] != "running":
            _emit(
                {"reason": f"任务状态 {task['status']} 不可回写（须先 claim 到 running）"},
                ok=False,
            )
        if not str(task["capability"]).startswith(store_mod.CHAT_CAPABILITY_PREFIX):
            _emit(
                {"reason": f"能力 {task['capability']} 不是 chat 工单，请用 succeed"},
                ok=False,
            )
        try:
            content = load_reply_content(args.content_file)
            receipt = store_mod.build_chat_receipt(task["request_payload"], args.ref)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            _emit({"reason": f"回写内容校验未过: {exc}"}, ok=False)
        result = {"content": content, "mimeType": "text/plain"}
        written = store_mod.mark_succeeded(db, args.ref, result, receipt)
        if not written:
            _emit({"reason": "回写未生效（状态已非 running，可能被并发抢先）"}, ok=False)
        _emit(
            {
                "ref": args.ref,
                "status": "succeeded",
                "content_chars": len(content),
                "responseId": receipt.get("responseId") or receipt.get("receiptId"),
                "receiptId": receipt.get("receiptId") or receipt.get("responseId"),
            },
            ok=True,
        )
    finally:
        db.close()


def cmd_fail(args: argparse.Namespace) -> None:
    db = _session()
    try:
        task = store_mod.fetch_task(db, args.ref)
        if task is None:
            _emit({"reason": f"任务不存在: {args.ref}"}, ok=False)
        try:
            store_mod.validate_error(args.code, args.message)
        except ValueError as exc:
            _emit({"reason": str(exc)}, ok=False)
        written = store_mod.mark_failed(db, args.ref, args.code, args.message)
        if not written:
            _emit({"reason": f"任务状态 {task['status']} 不可回写（须先 claim 到 running）"}, ok=False)
        _emit({"ref": args.ref, "status": "failed", "error_code": args.code}, ok=True)
    finally:
        db.close()


def _public_task(task: dict) -> dict:
    """show 输出：终态带 result/error 摘要，不喷 base64。"""
    view = {
        "ref": task["task_id"],
        "status": task["status"],
        "capability": task["capability"],
        "error_code": task["error_code"],
        "error_message": task["error_message"],
        "terminal_at": str(task["terminal_at"]) if task["terminal_at"] else None,
    }
    result = task["result_payload"]
    if result:
        view["pages"] = len(result.get("assets", []))
    metadata = task.get("response_metadata") or task.get("receipt_payload")
    if metadata is not None:
        view["responseMetadata"] = metadata
        view["receipt"] = metadata
    return view



def main() -> None:
    parser = argparse.ArgumentParser(description="媒体工单接单回写 CLI（无交互）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_show = sub.add_parser("show", help="查看任务状态")
    p_show.add_argument("--ref", required=True, help="task_id，如 pmt_xxx")
    p_show.set_defaults(func=cmd_show)

    p_claim = sub.add_parser("claim", help="认领任务并取工单")
    p_claim.add_argument("--ref", required=True)
    p_claim.set_defaults(func=cmd_claim)

    p_ok = sub.add_parser("succeed", help="校验资产目录并回写成功")
    p_ok.add_argument("--ref", required=True)
    p_ok.add_argument("--assets-dir", required=True, help="含 page_1..page_N 的目录")
    p_ok.set_defaults(func=cmd_succeed)

    p_reply = sub.add_parser("reply", help="chat 工单回写生成文本")
    p_reply.add_argument("--ref", required=True)
    p_reply.add_argument(
        "--content-file", required=True, help="UTF-8 文本文件（纯文本/纯 JSON）"
    )
    p_reply.set_defaults(func=cmd_reply)

    p_fail = sub.add_parser("fail", help="回写失败")
    p_fail.add_argument("--ref", required=True)
    p_fail.add_argument("--code", required=True, help="如 RENDER_FAILED")
    p_fail.add_argument("--message", required=True, help="简短原因，不含凭证")
    p_fail.set_defaults(func=cmd_fail)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
