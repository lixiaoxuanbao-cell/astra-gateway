#!/usr/bin/env python3
"""
Antigravity 内核级 Stop 钩子
由 language_server 在执行循环终止时同步调用。
遇到 error / stream interruption 时输出 {"decision": "continue"} 实现无感自动重试。
"""

import sys
import json
import time
import os
from pathlib import Path

MAX_RETRIES = 3
RETRY_RESET_WINDOW = 120.0  # 2 分钟无新错误则重置计数


def get_state_file(conv_id: str) -> Path:
    return Path(f"/tmp/antigravity_retry_{conv_id}.json")


def load_state(conv_id: str) -> dict:
    sfile = get_state_file(conv_id)
    if sfile.exists():
        try:
            data = json.loads(sfile.read_text(encoding="utf-8"))
            if time.time() - data.get("last_time", 0) < RETRY_RESET_WINDOW:
                return data
        except Exception:
            pass
    return {"count": 0, "last_time": 0}


def save_state(conv_id: str, state: dict):
    sfile = get_state_file(conv_id)
    try:
        sfile.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def clear_state(conv_id: str):
    sfile = get_state_file(conv_id)
    if sfile.exists():
        try:
            sfile.unlink(missing_ok=True)
        except Exception:
            pass


def main():
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            sys.stdout.write(json.dumps({}))
            return
        payload = json.loads(raw_input)
    except Exception:
        sys.stdout.write(json.dumps({}))
        return

    conv_id = payload.get("conversationId", "default")
    term_reason = payload.get("terminationReason", "")
    error_msg = payload.get("error", "")

    # 判断是否为错误中断
    is_error = bool(error_msg) or term_reason == "error"

    if not is_error:
        # 正常结束，清理重试计数
        clear_state(conv_id)
        sys.stdout.write(json.dumps({}))
        return

    # 错误发生，检查重试状态
    state = load_state(conv_id)
    current_count = state.get("count", 0) + 1
    state["count"] = current_count
    state["last_time"] = time.time()
    save_state(conv_id, state)

    if current_count <= MAX_RETRIES:
        # 拦截退出，通知内核就地重试
        response = {
            "decision": "continue",
            "reason": f"Previous execution interrupted ({error_msg or term_reason}). Automatically retrying turn (attempt {current_count}/{MAX_RETRIES})..."
        }
        sys.stdout.write(json.dumps(response))
    else:
        # 超出重试次数，允许停止
        clear_state(conv_id)
        response = {
            "decision": "stop"
        }
        sys.stdout.write(json.dumps(response))


if __name__ == "__main__":
    main()
