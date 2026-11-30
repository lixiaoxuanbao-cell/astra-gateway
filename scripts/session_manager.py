#!/usr/bin/env python3
"""Antigravity 项目会话创建与飞书路由/Thread 绑定统一 CLI。

供 Antigravity Skill 与运维脚本非交互调用，所有核心逻辑复用
src.services.antigravity_session_service（单一真相来源）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services import antigravity_session_service as svc  # noqa: E402


def _emit(payload: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if isinstance(payload, list):
        for item in payload:
            print(json.dumps(item, ensure_ascii=False))
        if not payload:
            print("(空列表)")
        return
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _cmd_list_projects(args: argparse.Namespace) -> Any:
    return svc.list_projects(include_virtual=args.include_virtual)


def _cmd_list_conversations(args: argparse.Namespace) -> Any:
    return svc.list_conversations(
        project=args.project,
        limit=args.limit,
        include_subagents=args.include_subagents,
    )


def _cmd_create_conversation(args: argparse.Namespace) -> Any:
    return svc.create_conversation(
        project=args.project,
        aliases=args.alias,
        bot_ids=args.bot,
        thread_ids=args.thread_id,
        root_id=args.root_id,
        chat_id=args.chat_id,
        thread_bot_id=args.thread_bot_id,
        set_active=args.set_active,
        bind_media_workorder=args.bind_media,
        takeover_from=args.takeover_from,
        include_threads_on_takeover=args.include_threads,
        initial_prompt=args.initial_prompt,
        title=args.title,
        update_last_view_time=not args.no_view_time,
    )


def _cmd_bind_thread(args: argparse.Namespace) -> Any:
    return svc.bind_thread(
        thread_id=args.thread_id,
        target=args.target,
        root_id=args.root_id,
        parent_id=args.parent_id,
        alias=args.alias,
        chat_id=args.chat_id,
        bot_id=args.bot_id,
    )


def _cmd_unbind_thread(args: argparse.Namespace) -> Any:
    return svc.unbind_thread(
        thread_id=args.thread_id,
        root_id=args.root_id,
        parent_id=args.parent_id,
    )


def _cmd_list_threads(args: argparse.Namespace) -> Any:
    return svc.list_threads(
        conversation_id=args.conversation_id,
        alias=args.alias,
        limit=args.limit,
    )


def _cmd_bind_alias(args: argparse.Namespace) -> Any:
    return svc.bind_alias(args.alias, args.conversation_id)


def _cmd_unbind_alias(args: argparse.Namespace) -> Any:
    return svc.unbind_alias(args.alias)


def _cmd_bind_bot(args: argparse.Namespace) -> Any:
    return svc.bind_bot(args.bot_id, args.conversation_id)


def _cmd_unbind_bot(args: argparse.Namespace) -> Any:
    return svc.unbind_bot(args.bot_id)


def _cmd_bind_active(args: argparse.Namespace) -> Any:
    return svc.bind_active_conversation(args.conversation_id)


def _cmd_bind_media(args: argparse.Namespace) -> Any:
    return svc.bind_media(args.conversation_id)


def _cmd_takeover(args: argparse.Namespace) -> Any:
    return svc.takeover_conversation(
        args.from_conv,
        args.to_conv,
        include_threads=args.include_threads,
    )


def _cmd_status(args: argparse.Namespace) -> Any:
    return svc.get_routing_status(thread_limit=args.thread_limit)


def _cmd_resolve_route(args: argparse.Namespace) -> Any:
    return svc.resolve_route(
        bot_id=args.bot_id,
        thread_id=args.thread_id,
        root_id=args.root_id,
        parent_id=args.parent_id,
        message_type=args.message_type,
    )


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")

    parser = argparse.ArgumentParser(
        description="Antigravity 会话创建与飞书路由/Thread 绑定管理工具"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_lp = sub.add_parser("list-projects", parents=[common], help="列出 Antigravity 项目")
    p_lp.add_argument("--include-virtual", action="store_true", help="包含 outside-of-project")
    p_lp.set_defaults(func=_cmd_list_projects)

    p_lc = sub.add_parser("list-conversations", parents=[common], help="列出项目会话及绑定")
    p_lc.add_argument("--project", help="按项目名称/UUID/路径过滤")
    p_lc.add_argument("--limit", type=int, default=30, help="返回条数，默认 30")
    p_lc.add_argument("--include-subagents", action="store_true", help="包含子代理会话")
    p_lc.set_defaults(func=_cmd_list_conversations)

    p_cc = sub.add_parser("create-conversation", parents=[common], help="在指定项目下新建会话")
    p_cc.add_argument("--project", required=True, help="项目名称、project_id 或本地路径")
    p_cc.add_argument("--alias", action="append", default=[], help="绑定别名（可重复传入）")
    p_cc.add_argument("--bot", action="append", default=[], help="绑定 Bot ID（可重复传入）")
    p_cc.add_argument("--thread-id", action="append", default=[], help="绑定飞书 Thread ID（可重复传入）")
    p_cc.add_argument("--root-id", help="同步绑定的飞书 root_id")
    p_cc.add_argument("--chat-id", default="", help="关联飞书 chat_id")
    p_cc.add_argument("--thread-bot-id", default="ops", help="Thread 记录的 bot_id，默认 ops")
    p_cc.add_argument("--set-active", action="store_true", help="设为默认活跃兜底会话")
    p_cc.add_argument("--bind-media", action="store_true", help="设为媒体工单专属会话")
    p_cc.add_argument("--takeover-from", help="接管指定旧会话 UUID 的别名/Bot/活跃兜底")
    p_cc.add_argument("--include-threads", action="store_true", help="takeover 时连带迁移 Thread 绑定")
    p_cc.add_argument("--initial-prompt", help="可选：发送首条指令（可能触发 Daemon 旁路推送）")
    p_cc.add_argument("--title", default="", help="发送首条指令时的会话标题")
    p_cc.add_argument("--no-view-time", action="store_true", help="跳过更新 lastUserViewTime")
    p_cc.set_defaults(func=_cmd_create_conversation)

    p_bt = sub.add_parser("bind-thread", parents=[common], help="绑定飞书 Thread 与会话")
    p_bt.add_argument("--thread-id", required=True, help="飞书 Thread ID / message_id")
    p_bt.add_argument("--target", required=True, help="目标会话 UUID 或已注册别名")
    p_bt.add_argument("--root-id", help="同步锚定的 root_id")
    p_bt.add_argument("--parent-id", help="同步锚定的 parent_id")
    p_bt.add_argument("--alias", help="显式显示别名")
    p_bt.add_argument("--chat-id", default="", help="关联飞书群 chat_id")
    p_bt.add_argument("--bot-id", default="ops", help="关联 bot_id，默认 ops")
    p_bt.set_defaults(func=_cmd_bind_thread)

    p_ut = sub.add_parser("unbind-thread", parents=[common], help="解除飞书 Thread 绑定")
    p_ut.add_argument("--thread-id", required=True, help="飞书 Thread ID")
    p_ut.add_argument("--root-id", help="同步清理的 root_id")
    p_ut.add_argument("--parent-id", help="同步清理的 parent_id")
    p_ut.set_defaults(func=_cmd_unbind_thread)

    p_lt = sub.add_parser("list-threads", parents=[common], help="列出 Thread 绑定")
    p_lt.add_argument("--conversation-id", help="按会话 UUID 过滤")
    p_lt.add_argument("--alias", help="按别名过滤")
    p_lt.add_argument("--limit", type=int, default=50, help="返回条数，默认 50")
    p_lt.set_defaults(func=_cmd_list_threads)

    p_ba = sub.add_parser("bind-alias", parents=[common], help="绑定别名")
    p_ba.add_argument("--alias", required=True, help="别名")
    p_ba.add_argument("--conversation-id", required=True, help="会话 UUID")
    p_ba.set_defaults(func=_cmd_bind_alias)

    p_ua = sub.add_parser("unbind-alias", parents=[common], help="移除别名")
    p_ua.add_argument("--alias", required=True, help="别名")
    p_ua.set_defaults(func=_cmd_unbind_alias)

    p_bb = sub.add_parser("bind-bot", parents=[common], help="绑定 Bot 专属会话")
    p_bb.add_argument("--bot-id", required=True, help="Bot ID")
    p_bb.add_argument("--conversation-id", required=True, help="会话 UUID")
    p_bb.set_defaults(func=_cmd_bind_bot)

    p_ub = sub.add_parser("unbind-bot", parents=[common], help="解除 Bot 专属会话")
    p_ub.add_argument("--bot-id", required=True, help="Bot ID")
    p_ub.set_defaults(func=_cmd_unbind_bot)

    p_bac = sub.add_parser("bind-active", parents=[common], help="绑定默认活跃兜底会话")
    p_bac.add_argument("--conversation-id", required=True, help="会话 UUID")
    p_bac.set_defaults(func=_cmd_bind_active)

    p_bm = sub.add_parser("bind-media", parents=[common], help="绑定媒体工单专属会话")
    p_bm.add_argument("--conversation-id", required=True, help="会话 UUID")
    p_bm.set_defaults(func=_cmd_bind_media)

    p_tk = sub.add_parser("takeover", parents=[common], help="将旧会话路由接管到新会话")
    p_tk.add_argument("--from", dest="from_conv", required=True, help="原会话 UUID")
    p_tk.add_argument("--to", dest="to_conv", required=True, help="新会话 UUID")
    p_tk.add_argument("--include-threads", action="store_true", help="连带迁移 Thread 绑定")
    p_tk.set_defaults(func=_cmd_takeover)

    p_st = sub.add_parser("status", parents=[common], help="查看当前路由状态")
    p_st.add_argument("--thread-limit", type=int, default=20, help="最近 Thread 绑定展示条数")
    p_st.set_defaults(func=_cmd_status)

    p_rr = sub.add_parser("resolve-route", parents=[common], help="模拟解析消息最终目标会话")
    p_rr.add_argument("--bot-id", default="ops", help="Bot ID，默认 ops")
    p_rr.add_argument("--thread-id", help="Thread ID")
    p_rr.add_argument("--root-id", help="root_id")
    p_rr.add_argument("--parent-id", help="parent_id")
    p_rr.add_argument("--message-type", default="text", help="消息类型，默认 text")
    p_rr.set_defaults(func=_cmd_resolve_route)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func: Callable[[argparse.Namespace], Any] = args.func
    try:
        result = func(args)
        _emit(result, getattr(args, "json", False))
        return 0
    except (svc.AntigravitySessionError, ValueError) as exc:
        err = {"success": False, "error": str(exc)}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
