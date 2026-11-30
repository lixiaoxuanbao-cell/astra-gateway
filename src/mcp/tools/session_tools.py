"""Antigravity 会话创建与飞书 Thread/路由绑定 MCP 工具。

暴露给 Agent 的本地控制面工具（无需消费端 api_key）：
- antigravity_list_projects
- antigravity_list_conversations
- antigravity_create_conversation
- antigravity_bind_thread
- antigravity_unbind_thread
- antigravity_bind_routing
- antigravity_get_routing_status
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from src.services import antigravity_session_service as svc

logger = logging.getLogger(__name__)

TOOL_NAMES = frozenset(
    {
        "antigravity_list_projects",
        "antigravity_list_conversations",
        "antigravity_create_conversation",
        "antigravity_bind_thread",
        "antigravity_unbind_thread",
        "antigravity_bind_routing",
        "antigravity_get_routing_status",
    }
)


def _require_str(args: Dict[str, Any], key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"缺少必填字符串参数: {key}")
    return val.strip()


def _str_list(val: Any) -> List[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [val] if val.strip() else []
    if isinstance(val, list):
        return [str(x).strip() for x in val if isinstance(x, str) and x.strip()]
    raise ValueError("列表参数必须为字符串数组")


async def antigravity_list_projects(args: Dict[str, Any]) -> Dict[str, Any]:
    """列出本机 Antigravity 已注册项目及关联工作区 URI。"""
    include_virtual = bool(args.get("include_virtual", False))
    try:
        projects = svc.list_projects(include_virtual=include_virtual)
        return {"success": True, "total": len(projects), "projects": projects}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def antigravity_list_conversations(args: Dict[str, Any]) -> Dict[str, Any]:
    """列出项目下的 Antigravity 会话及其别名/Bot/Thread 绑定状态。"""
    project = args.get("project")
    raw_limit = args.get("limit")
    limit = 30 if raw_limit is None else int(raw_limit)
    include_subagents = bool(args.get("include_subagents", False))
    try:
        items = svc.list_conversations(
            project=str(project).strip() if project else None,
            limit=limit,
            include_subagents=include_subagents,
        )
        return {"success": True, "total": len(items), "conversations": items}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def antigravity_create_conversation(args: Dict[str, Any]) -> Dict[str, Any]:
    """在指定项目下创建 Antigravity 会话，并按需一步完成路由/Thread/接管绑定。"""
    try:
        project = _require_str(args, "project")
        data = svc.create_conversation(
            project=project,
            aliases=_str_list(args.get("aliases")),
            bot_ids=_str_list(args.get("bot_ids")),
            thread_ids=_str_list(args.get("thread_ids")),
            root_id=args.get("root_id"),
            chat_id=str(args.get("chat_id") or ""),
            thread_bot_id=str(args.get("thread_bot_id") or "ops"),
            set_active=bool(args.get("set_active", False)),
            bind_media_workorder=bool(args.get("bind_media_workorder", False)),
            takeover_from=args.get("takeover_from"),
            include_threads_on_takeover=bool(
                args.get("include_threads_on_takeover", False)
            ),
            initial_prompt=args.get("initial_prompt"),
            title=str(args.get("title") or ""),
            update_last_view_time=bool(args.get("update_last_view_time", True)),
        )
        return {"success": True, **data}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def antigravity_bind_thread(args: Dict[str, Any]) -> Dict[str, Any]:
    """绑定飞书 Thread ID（root_id/message_id）至指定会话或别名（P1 显式绑定）。"""
    try:
        thread_id = _require_str(args, "thread_id")
        target = _require_str(args, "target")
        data = svc.bind_thread(
            thread_id=thread_id,
            target=target,
            root_id=args.get("root_id"),
            parent_id=args.get("parent_id"),
            alias=args.get("alias"),
            chat_id=str(args.get("chat_id") or ""),
            bot_id=str(args.get("bot_id") or "ops"),
        )
        return {"success": True, **data}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def antigravity_unbind_thread(args: Dict[str, Any]) -> Dict[str, Any]:
    """解除飞书 Thread ID 的显式会话绑定。"""
    try:
        thread_id = _require_str(args, "thread_id")
        data = svc.unbind_thread(
            thread_id=thread_id,
            root_id=args.get("root_id"),
            parent_id=args.get("parent_id"),
        )
        return {"success": True, **data}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def antigravity_bind_routing(args: Dict[str, Any]) -> Dict[str, Any]:
    """统一管理别名、Bot 映射、活跃兜底、媒体工单绑定与旧会话接管。"""
    try:
        action = _require_str(args, "action").lower()
        if action == "bind_alias":
            result = svc.bind_alias(
                _require_str(args, "alias"),
                _require_str(args, "conversation_id"),
            )
        elif action == "unbind_alias":
            result = svc.unbind_alias(_require_str(args, "alias"))
        elif action == "bind_bot":
            result = svc.bind_bot(
                _require_str(args, "bot_id"),
                _require_str(args, "conversation_id"),
            )
        elif action == "unbind_bot":
            result = svc.unbind_bot(_require_str(args, "bot_id"))
        elif action == "bind_active":
            result = svc.bind_active_conversation(_require_str(args, "conversation_id"))
        elif action == "bind_media":
            result = svc.bind_media(_require_str(args, "conversation_id"))
        elif action == "takeover":
            result = svc.takeover_conversation(
                _require_str(args, "from_conversation_id"),
                _require_str(args, "to_conversation_id"),
                include_threads=bool(args.get("include_threads", False)),
            )
        else:
            raise ValueError(
                f"不支持的 action: {action!r}，"
                "可选: bind_alias, unbind_alias, bind_bot, unbind_bot, "
                "bind_active, bind_media, takeover"
            )
        return {"success": True, "action": action, **result}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def antigravity_get_routing_status(args: Dict[str, Any]) -> Dict[str, Any]:
    """查看会话路由总览，并可按参数模拟解析消息最终投递目标（resolve_route）。"""
    try:
        raw_thread_limit = args.get("thread_limit")
        thread_limit = 20 if raw_thread_limit is None else int(raw_thread_limit)
        status_data = svc.get_routing_status(thread_limit=thread_limit)
        filter_cid: Optional[str] = args.get("conversation_id")
        filter_alias: Optional[str] = args.get("alias")
        if filter_cid or filter_alias:
            status_data["filtered_threads"] = svc.list_threads(
                conversation_id=filter_cid,
                alias=filter_alias,
                limit=thread_limit,
            )
        if any(
            args.get(k)
            for k in ("bot_id", "thread_id", "root_id", "parent_id", "message_type")
        ):
            status_data["resolved_route"] = svc.resolve_route(
                bot_id=str(args.get("bot_id") or "ops"),
                thread_id=args.get("thread_id"),
                root_id=args.get("root_id"),
                parent_id=args.get("parent_id"),
                message_type=str(args.get("message_type") or "text"),
            )
        return {"success": True, **status_data}
    except (svc.AntigravitySessionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


def _schema(
    name: str,
    desc: str,
    props: Dict[str, Any],
    required: Optional[List[str]] = None,
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {
        "name": name,
        "description": desc,
        "inputSchema": {
            "type": "object",
            "properties": props,
        },
    }
    if required:
        schema["inputSchema"]["required"] = required
    return schema


def tool_schemas() -> Dict[str, Dict[str, Any]]:
    """返回 antigravity_* 会话与路由工具的 MCP Schema 定义。"""

    def _p(t: str, d: Optional[str] = None, **extra: Any) -> Dict[str, Any]:
        obj: Dict[str, Any] = {"type": t}
        if d:
            obj["description"] = d
        obj.update(extra)
        return obj

    return {
        "antigravity_list_projects": _schema(
            "antigravity_list_projects",
            "列出本机 Antigravity 已注册项目（project_id、name、workspace_uris）",
            {
                "include_virtual": _p(
                    "boolean", "是否包含 outside-of-project 虚拟项目，默认 false"
                )
            },
        ),
        "antigravity_list_conversations": _schema(
            "antigravity_list_conversations",
            "列出指定项目或工作区下的 Antigravity 会话及其别名/Bot/Thread/活跃兜底绑定状态",
            {
                "project": _p(
                    "string",
                    "可选：项目名称（如 astra_gateway/smartbaby）、project_id 或本地路径",
                ),
                "limit": _p("integer", "返回最大条数，默认 30", default=30),
                "include_subagents": _p("boolean", "是否包含子代理会话，默认 false"),
            },
        ),
        "antigravity_create_conversation": _schema(
            "antigravity_create_conversation",
            (
                "在指定 Antigravity 项目下创建新会话（通过 LanguageServer StartCascade + projectEnvConfig "
                "绑定项目归属），并支持一步设置别名、Bot 映射、Thread 绑定、活跃兜底、媒体工单或接管旧会话。"
                "不传 initial_prompt 时仅创建空闲会话，避免触发 OrphanCompensator 向飞书群发测试卡片。"
            ),
            {
                "project": _p(
                    "string",
                    "项目名称（如 astra_gateway、smartbaby）、project_id 或工作区目录路径",
                ),
                "aliases": _p(
                    "array",
                    "要绑定的别名列表（如 ['astra', 'ops']）",
                    items={"type": "string"},
                ),
                "bot_ids": _p(
                    "array",
                    "要绑定的 Bot ID 列表（如 ['ops']）",
                    items={"type": "string"},
                ),
                "thread_ids": _p(
                    "array",
                    "要同步绑定的飞书 Thread ID 列表（om_...）",
                    items={"type": "string"},
                ),
                "root_id": _p(
                    "string",
                    "可选：飞书根消息 root_id（与 thread_ids 一并写入 thread_conversation_map）",
                ),
                "chat_id": _p("string", "可选：关联飞书群 chat_id（如 oc_...）"),
                "thread_bot_id": _p(
                    "string", "Thread 记录关联的 bot_id，默认 ops", default="ops"
                ),
                "set_active": _p(
                    "boolean",
                    "是否设为默认活跃兜底会话（data/active_conversation.txt）",
                ),
                "bind_media_workorder": _p(
                    "boolean", "是否设为媒体工单专属会话（media/media_workorder）"
                ),
                "takeover_from": _p(
                    "string",
                    "可选：接管该旧会话 UUID（如原 Untitled Conversation）名下的别名/Bot/活跃兜底",
                ),
                "include_threads_on_takeover": _p(
                    "boolean",
                    "takeover 时是否连带迁移旧会话的历史 Thread 映射，默认 false",
                ),
                "initial_prompt": _p(
                    "string",
                    "可选：创建后立即发送的首条用户指令（注意可能触发 Daemon 旁路回复）",
                ),
                "title": _p("string", "可选：发送 initial_prompt 时的会话标题"),
            },
            required=["project"],
        ),
        "antigravity_bind_thread": _schema(
            "antigravity_bind_thread",
            "设置飞书 Thread ID（root_id/parent_id/message_id）与 Antigravity 会话的 P1 显式路由绑定（写入 data/thread_conversation_map.json）",
            {
                "thread_id": _p("string", "飞书 Thread ID / 根消息 ID（如 om_...）"),
                "target": _p(
                    "string",
                    "目标会话 UUID 或已注册别名（如 astra、smartbaby、polyquant）",
                ),
                "root_id": _p("string", "可选：同步锚定的 root_id"),
                "parent_id": _p("string", "可选：同步锚定的 parent_id"),
                "alias": _p(
                    "string",
                    "可选：显示用别名覆盖（不传则从 conversation_aliases 自动反查）",
                ),
                "chat_id": _p("string", "可选：飞书群 chat_id（oc_...）"),
                "bot_id": _p("string", "可选：关联 bot_id，默认 ops", default="ops"),
            },
            required=["thread_id", "target"],
        ),
        "antigravity_unbind_thread": _schema(
            "antigravity_unbind_thread",
            "解除飞书 Thread ID 与 Antigravity 会话的显式绑定",
            {
                "thread_id": _p("string", "要解绑的飞书 Thread ID"),
                "root_id": _p("string", "可选：同步清理的 root_id"),
                "parent_id": _p("string", "可选：同步清理的 parent_id"),
            },
            required=["thread_id"],
        ),
        "antigravity_bind_routing": _schema(
            "antigravity_bind_routing",
            "统一管理会话路由：绑定/解绑别名、绑定/解绑 Bot、设置活跃兜底、绑定媒体工单、或从旧会话 takeover 迁移路由",
            {
                "action": _p(
                    "string",
                    "操作类型",
                    enum=[
                        "bind_alias",
                        "unbind_alias",
                        "bind_bot",
                        "unbind_bot",
                        "bind_active",
                        "bind_media",
                        "takeover",
                    ],
                ),
                "conversation_id": _p("string", "目标会话 UUID（bind_* 动作必填）"),
                "alias": _p("string", "别名（bind_alias / unbind_alias 必填）"),
                "bot_id": _p("string", "Bot ID（bind_bot / unbind_bot 必填）"),
                "from_conversation_id": _p("string", "原会话 UUID（takeover 必填）"),
                "to_conversation_id": _p("string", "新会话 UUID（takeover 必填）"),
                "include_threads": _p(
                    "boolean", "takeover 时是否连带迁移历史 Thread 绑定，默认 false"
                ),
            },
            required=["action"],
        ),
        "antigravity_get_routing_status": _schema(
            "antigravity_get_routing_status",
            "查看当前活跃会话、别名表、Bot 映射、Thread 绑定数与 Daemon 状态，并可模拟解析某条消息的目标会话",
            {
                "thread_limit": _p(
                    "integer", "返回最近 Thread 绑定条数，默认 20", default=20
                ),
                "conversation_id": _p(
                    "string", "可选：按会话 UUID 过滤返回的 Thread 列表"
                ),
                "alias": _p("string", "可选：按别名过滤返回的 Thread 列表"),
                "bot_id": _p("string", "可选：模拟路由解析使用的 bot_id"),
                "thread_id": _p("string", "可选：模拟路由解析使用的 thread_id"),
                "root_id": _p("string", "可选：模拟路由解析使用的 root_id"),
                "parent_id": _p("string", "可选：模拟路由解析使用的 parent_id"),
                "message_type": _p(
                    "string",
                    "可选：模拟消息类型（text / media_workorder / chat_workorder）",
                ),
            },
        ),
    }
