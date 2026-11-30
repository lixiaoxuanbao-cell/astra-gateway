"""
MCP Server for Astra Gateway
Implements stdio transport for Model Context Protocol (MCP)
Provides a standalone implementation without external MCP SDK dependencies.

Strictly follows the unified SenderService architecture.
"""

import asyncio
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.database import get_db_session
from ..core.logging_config import get_logger
from ..core.masking import mask_api_key
from ..core.registry import ConsumerRegistry
from ..core.security import SecurityManager
from ..models.consumer import Consumer
from ..models.mcp_idempotency import MCPIdempotency
from ..models.received_message import ReceivedMessage
from ..models.sent_message import SentMessage
from ..services.dispatch_errors import (
    DispatchError,
)
from ..services.message_dispatcher import (
    DispatchRequest,
    DispatchSource,
    MessageDispatcher,
)
from ..services.sender_service import get_sender_service

logger = get_logger(__name__)


@dataclass(frozen=True)
class MCPContext:
    """MCP 服务依赖容器，替代全局变量"""

    db_session: Session
    registry: ConsumerRegistry
    security: SecurityManager


# --- Idempotency Check ---
_IDEMPOTENCY_TTL_SECONDS = 120


def _check_idempotency(tool_name: str, args: dict, db_session: Session) -> bool:
    """Check if exactly same args were processed recently (DB-backed).

    Returns True if this is a duplicate request within the TTL window.
    Also purges expired records on each call.
    """
    hash_block = {k: v for k, v in args.items() if k not in ("api_key", "api_secret")}
    hash_str = f"{tool_name}:{json.dumps(hash_block, sort_keys=True)}"
    req_hash = hashlib.sha256(hash_str.encode()).hexdigest()

    now = datetime.utcnow()

    try:
        # Purge expired records
        db_session.query(MCPIdempotency).filter(MCPIdempotency.expires_at < now).delete(
            synchronize_session=False
        )

        # Check for existing non-expired record
        exists = (
            db_session.query(MCPIdempotency.id)
            .filter(
                MCPIdempotency.request_hash == req_hash,
                MCPIdempotency.expires_at > now,
            )
            .first()
            is not None
        )

        if exists:
            db_session.commit()
            return True

        # Insert new record
        record = MCPIdempotency(
            request_hash=req_hash,
            created_at=now,
            expires_at=now + timedelta(seconds=_IDEMPOTENCY_TTL_SECONDS),
        )
        db_session.add(record)
        db_session.commit()
        return False

    except IntegrityError:
        # Concurrent insert with same hash — treat as duplicate
        db_session.rollback()
        return True
    except Exception as e:
        logger.error(f"Idempotency check failed: {e}")
        db_session.rollback()
        return False


# Bot 工具名称集合，用于路由分发
_BOT_TOOL_NAMES = frozenset(
    {
        "register_bot",
        "list_bots",
        "get_bot",
        "update_bot",
        "deactivate_bot",
        "bind_consumer_bot",
        "unbind_consumer_bot",
        "list_bindings",
        "set_default_chat",
        "get_chat_members",
        "sync_chat_members",
        "get_chat_info",
    }
)

# 飞书多维表格工具：dispatch 以 bitable_ 前缀路由，
# 权威工具名单见 tools/bitable_tools.py 的 TOOL_NAMES（单一真源）

# 模块级缓存，仅供 initialize_services 内部使用
_cached_ctx: Optional[MCPContext] = None


def initialize_services() -> MCPContext:
    """Initialize registry, security and sender services.

    Returns a cached MCPContext on subsequent calls (idempotent).
    """
    global _cached_ctx

    if _cached_ctx is not None:
        return _cached_ctx

    db_session = get_db_session()
    security = SecurityManager(db_session)
    registry = ConsumerRegistry(db_session, security)

    # Initialize global sender service (DB-first, config fallback)
    sender_service = get_sender_service()
    sender_service.initialize()

    _cached_ctx = MCPContext(
        db_session=db_session,
        registry=registry,
        security=security,
    )
    return _cached_ctx


def cleanup_services(ctx: MCPContext) -> None:
    """清理服务资源"""
    global _cached_ctx

    try:
        if ctx.db_session:
            ctx.db_session.close()
            logger.info("Database session closed")
    except Exception as e:
        logger.error(f"Error closing database session: {e}")

    _cached_ctx = None
    logger.info("Services cleaned up")


class MCPServer:
    """
    MCP Server implementation for Astra Gateway
    Implements JSON-RPC 2.0 over stdio transport
    """

    def __init__(
        self, ctx: MCPContext, name: str = "feishu-gateway", version: str = "1.0.0"
    ):
        self.ctx = ctx
        self.name = name
        self.version = version
        self.tools = self._define_tools()
        # 注册飞书多维表格工具（schema 定义集中在 tools/bitable_tools.py）
        from .tools import bitable_tools, session_tools

        self.tools.update(bitable_tools.tool_schemas())
        # 注册 Antigravity 会话创建与 Thread/路由绑定工具
        self.tools.update(session_tools.tool_schemas())

    def _define_tools(self) -> Dict[str, Dict[str, Any]]:
        """Define available MCP tools"""
        return {
            "register_consumer": {
                "name": "register_consumer",
                "description": "Register a new consumer to Astra Gateway. Creates a new consumer with API credentials.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Unique consumer name",
                        },
                        "type": {
                            "type": "string",
                            "description": "Consumer type (e.g., skill_radar, news_radar)",
                        },
                        "owner_name": {"type": "string"},
                        "owner_email": {"type": "string"},
                        "description": {"type": "string"},
                        "webhook_url": {"type": "string"},
                        "permissions": {"type": "array", "items": {"type": "string"}},
                        "rate_limit": {"type": "integer"},
                    },
                    "required": ["name", "type", "owner_name", "owner_email"],
                },
            },
            "send_message": {
                "name": "send_message",
                "description": "Send a message through the gateway. Supports multiple message types. Requires API-Key/Secret authentication.\n\nMessage Types:\n- text: Plain text message\n- post: Rich text article (sender implementation)\n- card: Interactive card with elements\n- image: Image file (requires file_path)\n- file: Generic file (requires file_path)\n- audio: Audio file (requires file_path)\n- video: Video file (requires file_path)\n- merge_forward: Forward multiple messages together",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {
                            "type": "string",
                            "description": "Consumer API Key",
                        },
                        "api_secret": {
                            "type": "string",
                            "description": "Consumer API Secret",
                        },
                        "bot_id": {
                            "type": "string",
                            "description": "Bot ID (e.g., astra, ops, nebula)",
                        },
                        "message_type": {
                            "type": "string",
                            "enum": [
                                "text",
                                "post",
                                "card",
                                "image",
                                "file",
                                "audio",
                                "video",
                                "merge_forward",
                                "interactive",
                            ],
                            "description": "Message type to send",
                        },
                        "content": {
                            "type": ["string", "object"],
                            "description": "Message content:\n- text/post: string text content\n- card: {'title': '...', 'content': '...'}\n- media: description text\n- merge_forward: list of message IDs to forward",
                        },
                        "file_path": {
                            "type": "string",
                            "description": "Required for image/file/audio/video: absolute path to local file",
                        },
                        "thumbnail_path": {
                            "type": "string",
                            "description": "Optional cover image for video messages (jpg/png). If omitted, the gateway auto-extracts the first frame via ffmpeg when available.",
                        },
                        "duration_ms": {
                            "type": "integer",
                            "description": "Optional video duration in milliseconds. If omitted, the gateway probes it via ffprobe when available.",
                        },
                        "chat_id": {
                            "type": "string",
                            "description": "Optional destination chat ID. If omitted, the gateway will attempt to automatically infer the correct chat based on active user sessions.",
                        },
                        "thread_id": {
                            "type": "string",
                            "description": "Optional root thread ID for threaded conversations",
                        },
                        "parent_id": {
                            "type": "string",
                            "description": "Optional parent message ID for replies",
                        },
                        "at_user_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional list of user IDs to @ mention",
                        },
                    },
                    "required": [
                        "api_key",
                        "api_secret",
                        "bot_id",
                        "message_type",
                        "content",
                    ],
                },
            },
            "publish_doc": {
                "name": "publish_doc",
                "description": "Publish a Local Markdown file as a Feishu document.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "bot_id": {"type": "string"},
                        "markdown_file": {
                            "type": "string",
                            "description": "Absolute path to markdown file",
                        },
                        "doc_title": {"type": "string"},
                    },
                    "required": [
                        "api_key",
                        "api_secret",
                        "bot_id",
                        "markdown_file",
                        "doc_title",
                    ],
                },
            },
            "deactivate_bot": {
                "name": "deactivate_bot",
                "description": "Deactivate an existing bot.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"bot_id": {"type": "string"}},
                    "required": ["bot_id"],
                },
            },
            "get_status": {
                "name": "get_status",
                "description": "Get gateway health and statistics (Admin only).",
                "inputSchema": {
                    "type": "object",
                    "properties": {"admin_token": {"type": "string"}},
                    "required": ["admin_token"],
                },
            },
            "watchdog_get_status": {
                "name": "watchdog_get_status",
                "description": "Get watchdog current status (Claude Code state and task queue).",
                "inputSchema": {
                    "type": "object",
                    "properties": {"admin_token": {"type": "string"}},
                    "required": ["admin_token"],
                },
            },
            "watchdog_add_tasks": {
                "name": "watchdog_add_tasks",
                "description": "Add tasks to watchdog queue for automatic injection.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "parent_task": {
                            "type": "string",
                            "description": "Parent task identifier",
                        },
                        "tasks": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of task contents",
                        },
                        "admin_token": {"type": "string"},
                    },
                    "required": ["tasks", "admin_token"],
                },
            },
            "watchdog_clear_tasks": {
                "name": "watchdog_clear_tasks",
                "description": "Clear all tasks from watchdog queue.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"admin_token": {"type": "string"}},
                    "required": ["admin_token"],
                },
            },
            "watchdog_list_tasks": {
                "name": "watchdog_list_tasks",
                "description": "List all tasks in watchdog queue.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"admin_token": {"type": "string"}},
                    "required": ["admin_token"],
                },
            },
            # --- Bot 管理工具 ---
            "register_bot": {
                "name": "register_bot",
                "description": "注册新 Bot。需要 api_key/api_secret 认证。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {
                            "type": "string",
                            "description": "Consumer API Key",
                        },
                        "api_secret": {
                            "type": "string",
                            "description": "Consumer API Secret",
                        },
                        "name": {"type": "string", "description": "Bot 名称"},
                        "channel": {
                            "type": "string",
                            "description": "渠道（默认 feishu）",
                            "default": "feishu",
                        },
                        "app_id": {"type": "string", "description": "应用 App ID"},
                        "app_secret": {
                            "type": "string",
                            "description": "应用 App Secret（将加密存储）",
                        },
                        "description": {"type": "string", "description": "Bot 描述"},
                        "connection_type": {
                            "type": "string",
                            "description": "连接类型",
                            "default": "websocket",
                        },
                        "direction": {
                            "type": "string",
                            "description": "方向类型",
                            "default": "both",
                        },
                    },
                    "required": ["api_key", "api_secret", "app_id", "app_secret"],
                },
            },
            "list_bots": {
                "name": "list_bots",
                "description": "列出所有活跃的 Bot。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "channel": {"type": "string", "description": "按渠道过滤"},
                    },
                    "required": ["api_key", "api_secret"],
                },
            },
            "get_bot": {
                "name": "get_bot",
                "description": "获取 Bot 详情。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "bot_id": {"type": "string", "description": "Bot ID"},
                    },
                    "required": ["api_key", "api_secret", "bot_id"],
                },
            },
            "update_bot": {
                "name": "update_bot",
                "description": "更新 Bot 信息。支持更新 name/description/channel/connection_type/direction/status/app_id/app_secret。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "bot_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "channel": {"type": "string"},
                        "connection_type": {"type": "string"},
                        "direction": {"type": "string"},
                        "status": {"type": "string"},
                        "app_id": {"type": "string"},
                        "app_secret": {"type": "string"},
                    },
                    "required": ["api_key", "api_secret", "bot_id"],
                },
            },
            # --- Consumer-Bot 绑定管理工具 ---
            "bind_consumer_bot": {
                "name": "bind_consumer_bot",
                "description": "创建 Consumer-Bot-Chat 绑定关系。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "consumer_id": {
                            "type": "string",
                            "description": "消费者 ID（默认当前认证消费者）",
                        },
                        "bot_id": {"type": "string"},
                        "chat_id": {"type": "string", "description": "会话 ID"},
                        "chat_type": {"type": "string", "description": "会话类型"},
                        "is_default": {
                            "type": "boolean",
                            "description": "是否设为默认",
                            "default": False,
                        },
                    },
                    "required": ["api_key", "api_secret", "bot_id"],
                },
            },
            "unbind_consumer_bot": {
                "name": "unbind_consumer_bot",
                "description": "删除 Consumer-Bot 绑定（软删除）。不指定 chat_id 则解绑该 Bot 的所有会话。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "consumer_id": {"type": "string"},
                        "bot_id": {"type": "string"},
                        "chat_id": {"type": "string"},
                    },
                    "required": ["api_key", "api_secret", "bot_id"],
                },
            },
            "list_bindings": {
                "name": "list_bindings",
                "description": "查询 Consumer-Bot 绑定关系列表。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "consumer_id": {"type": "string"},
                        "bot_id": {"type": "string", "description": "按 Bot 过滤"},
                    },
                    "required": ["api_key", "api_secret"],
                },
            },
            "set_default_chat": {
                "name": "set_default_chat",
                "description": "设置 Consumer 的默认会话绑定。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "consumer_id": {"type": "string"},
                        "bot_id": {"type": "string"},
                        "chat_id": {"type": "string"},
                    },
                    "required": ["api_key", "api_secret", "bot_id"],
                },
            },
            # --- 群聊成员工具 ---
            "get_chat_members": {
                "name": "get_chat_members",
                "description": "获取群聊的成员列表",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "chat_id": {"type": "string"},
                    },
                    "required": ["api_key", "api_secret", "chat_id"],
                },
            },
            "sync_chat_members": {
                "name": "sync_chat_members",
                "description": "触发群聊成员同步",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string"},
                        "api_secret": {"type": "string"},
                        "bot_id": {"type": "string"},
                        "chat_id": {
                            "type": "string",
                            "description": "如果为空，则同步 bot 所在的所有群",
                        },
                    },
                    "required": ["api_key", "api_secret", "bot_id"],
                },
            },
            # --- Relay 长轮询事件总线工具 ---
            "relay_listen": {
                "name": "relay_listen",
                "description": "长轮询等待/拉取分配给当前 Agent 的待处理消息与量化告警事件",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "consumer_id": {
                            "type": "string",
                            "description": "消费者ID，默认 antigravity",
                            "default": "antigravity",
                        },
                        "timeout_seconds": {
                            "type": "integer",
                            "description": "阻塞等待超时秒数 (1-300，默认 30)",
                            "default": 30,
                        },
                        "ack_message_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "上一次处理完毕需要确认 ACK 的 message_id 列表",
                        },
                    },
                },
            },
            "relay_push_event": {
                "name": "relay_push_event",
                "description": "向 Relay 中继队列注入自定义事件或量化异动告警",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "consumer_id": {
                            "type": "string",
                            "description": "接收事件的消费者ID，默认 antigravity",
                            "default": "antigravity",
                        },
                        "event_type": {
                            "type": "string",
                            "description": "事件类型，例如 quote_alert, timer_alarm, user_instruction",
                        },
                        "content": {
                            "description": "事件数据载荷 (字典或文本)",
                        },
                        "bot_id": {
                            "type": "string",
                            "description": "关联 Bot ID，默认 ops",
                            "default": "ops",
                        },
                    },
                    "required": ["event_type", "content"],
                },
            },
            "relay_ack": {
                "name": "relay_ack",
                "description": "确认并标记消息为已完成处理 (completed)",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "message_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "已处理完成的 message_id 列表",
                        },
                    },
                    "required": ["message_ids"],
                },
            },
        }

    async def run(self):
        """Run MCP server stdio loop"""
        while True:
            line = await asyncio.get_event_loop().run_in_executor(
                None, sys.stdin.readline
            )
            if not line:
                break

            try:
                request = json.loads(line)
                # JSON-RPC notification: 无 id 的消息按规范不响应
                if request.get("id") is None:
                    continue
                if request.get("method") == "initialize":
                    response = self._handle_initialize(request)
                elif request.get("method") == "tools/list":
                    response = self._handle_list_tools(request)
                elif request.get("method") == "tools/call":
                    response = await self._handle_call_tool(request)
                else:
                    response = self._error_response(
                        request.get("id"), -32601, "Method not found"
                    )

                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()
            except Exception as e:
                logger.error(f"Error handling request: {e}", exc_info=True)

    def _handle_initialize(self, request):
        return {
            "jsonrpc": "2.0",
            "id": request.get("id"),
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": self.name, "version": self.version},
                "capabilities": {"tools": {}},
            },
        }

    def _handle_list_tools(self, request):
        tools = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "inputSchema": t["inputSchema"],
            }
            for t in self.tools.values()
        ]
        return {"jsonrpc": "2.0", "id": request.get("id"), "result": {"tools": tools}}

    async def _handle_call_tool(self, request):
        params = request.get("params", {})
        name = params.get("name")
        args = params.get("arguments", {})

        ctx = self.ctx

        try:
            if name == "register_consumer":
                result = await register_consumer(ctx, args)
            elif name == "send_message":
                result = await send_message(ctx, args)
            elif name == "publish_doc":
                result = await publish_doc(ctx, args)
            elif name == "deactivate_bot":
                from .tools import bot_tools

                result = await bot_tools.deactivate_bot(
                    ctx.registry, ctx.db_session, args
                )
            elif name == "get_status":
                result = await get_status(ctx, args)
            elif name.startswith("watchdog_"):
                from src.mcp import watchdog_tools

                tool_name = name.replace("watchdog_", "")
                if hasattr(watchdog_tools, tool_name):
                    tool_func = getattr(watchdog_tools, tool_name)
                    result = tool_func(args)
                else:
                    result = {
                        "success": False,
                        "error": f"Unknown watchdog tool: {tool_name}",
                    }
            elif name in _BOT_TOOL_NAMES:
                from .tools import bot_tools

                tool_func = getattr(bot_tools, name)
                result = await tool_func(ctx.registry, ctx.db_session, args)
            elif name.startswith("bitable_"):
                from .tools import bitable_tools

                if name not in bitable_tools.TOOL_NAMES:
                    return self._error_response(
                        request.get("id"), -32601, f"Unknown tool: {name}"
                    )
                # 写操作先做幂等防重（120s 窗口，与 publish_doc 同机制）
                # _check_idempotency: True=重复（拦截），False=首次（放行）
                if name in bitable_tools.WRITE_TOOL_NAMES and _check_idempotency(
                    name, args, ctx.db_session
                ):
                    logger.warning(f"Idempotency hit for {name}")
                    result = {
                        "success": False,
                        "error": "重复请求：120 秒幂等窗口内已处理过相同参数",
                    }
                else:
                    tool_func = getattr(bitable_tools, name)
                    result = await tool_func(ctx.registry, args)
            elif name.startswith("relay_"):
                from .tools import relay_tools

                if name not in relay_tools.TOOL_NAMES:
                    return self._error_response(
                        request.get("id"), -32601, f"Unknown relay tool: {name}"
                    )
                tool_func = getattr(relay_tools, name)
                result = await tool_func(ctx.db_session, args)
            elif name.startswith("antigravity_"):
                from .tools import session_tools

                if name not in session_tools.TOOL_NAMES:
                    return self._error_response(
                        request.get("id"), -32601, f"Unknown session tool: {name}"
                    )
                tool_func = getattr(session_tools, name)
                result = await tool_func(args)
            else:
                return self._error_response(
                    request.get("id"), -32601, f"Unknown tool: {name}"
                )

            return {
                "jsonrpc": "2.0",
                "id": request.get("id"),
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, indent=2, ensure_ascii=False),
                        }
                    ]
                },
            }
        except Exception as e:
            logger.error(f"Tool execution failed: {e}", exc_info=True)
            # Return as a successful RPC but with clear error content
            error_data = {
                "success": False,
                "error_type": type(e).__name__,
                "error_message": str(e),
                "timestamp": datetime.now().isoformat(),
                "reminder": "Master, the gateway rejected this request. Please check the logs or your credentials.",
            }
            return {
                "jsonrpc": "2.0",
                "id": request.get("id"),
                "result": {
                    "isError": True,
                    "content": [
                        {
                            "type": "text",
                            "text": f"❌ MCP Tool Error ({name}):\n\n{json.dumps(error_data, indent=2, ensure_ascii=False)}",
                        }
                    ],
                },
            }

    def _error_response(self, id, code, message):
        return {"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}}


# --- Tool Implementation logic ---


async def register_consumer(ctx: MCPContext, args):
    consumer = ctx.registry.register_consumer(
        name=args["name"],
        consumer_type=args["type"],
        owner_name=args["owner_name"],
        owner_email=args["owner_email"],
        description=args.get("description"),
        webhook_url=args.get("webhook_url"),
        permissions=args.get("permissions"),
        rate_limit=args.get("rate_limit"),
        created_by="mcp_server",
    )
    return {
        "success": True,
        "consumer_id": consumer.consumer_id,
        "api_key": consumer.api_key,
        "api_secret": consumer._plain_api_secret,
    }


async def send_message(ctx: MCPContext, args):
    """发送消息（通过 MessageDispatcher 统一分发）"""
    # 认证：验证 API Key 和 Secret
    api_key = args.get("api_key")
    api_secret = args.get("api_secret")
    if not api_key or not api_secret:
        raise ValueError(
            "Security Level: HIGH. API Key and Secret are strictly required. Access denied."
        )

    consumer = ctx.registry.authenticate_consumer(api_key, api_secret)
    if not consumer:
        logger.error(f"Unauthorized access attempt with key: {mask_api_key(api_key)}")
        raise ValueError("Authentication Failed: Invalid API credentials.")

    # 权限验证
    bot_id = args["bot_id"]
    if not ctx.registry.validate_consumer_access(consumer, bot_id, "send_message"):
        raise ValueError(
            f"Permission Denied: Consumer has no access to bot '{bot_id}'."
        )

    chat_id = args.get("chat_id")
    if not chat_id:
        from ..models.bot import Bot
        from ..services.session_store import SessionStore

        session_store = SessionStore(ctx.db_session)
        session = session_store.get_active_session(bot_id, consumer.consumer_id)
        if session and session.chat_id:
            chat_id = session.chat_id
            logger.info(
                f"MCP send_message: chat_id auto-resolved from session_binding ({chat_id})"
            )
        else:
            # 降级到 Bot.default_chat_id
            bot = ctx.db_session.query(Bot).filter(Bot.bot_id == bot_id).first()
            if bot and bot.default_chat_id:
                chat_id = bot.default_chat_id
                logger.info(
                    f"MCP send_message: chat_id resolved from Bot.default_chat_id ({chat_id})"
                )
            else:
                logger.warning(
                    f"MCP send_message: chat_id unresolved for bot '{bot_id}', consumer '{consumer.consumer_id}'. Triggering silent_skip."
                )
                return {
                    "success": True,
                    "message_id": "msg_silent_skip",
                    "platform_message_id": "",
                    "status": "silent_skip",
                }

    # 自动 session 捕获
    if consumer.can_capture_session and chat_id:
        from ..models.gateway_session import GatewaySession
        from ..services.session_store import SessionStore

        session_store = SessionStore(ctx.db_session)

        # 优先查找已有 session（不创建新的，因为缺少 chat_type）
        session = (
            ctx.db_session.query(GatewaySession)
            .filter(
                GatewaySession.bot_id == bot_id,
                GatewaySession.chat_id == chat_id,
                GatewaySession.status == "active",
            )
            .first()
        )

        if session:
            # 更新 last_active_at 并绑定 consumer_id
            from datetime import datetime

            session.last_active_at = datetime.utcnow()
            if not session.consumer_id:
                session.consumer_id = consumer.consumer_id
            ctx.db_session.flush()
            logger.info(
                f"MCP send_message: auto-captured session {session.session_id} "
                f"for consumer {consumer.consumer_id}"
            )
        else:
            logger.debug(
                f"MCP send_message: no existing session found for bot={bot_id} chat={chat_id}, "
                f"skipping auto-capture (chat_type unknown)"
            )

    # 构建分发请求（不可变对象）
    dispatch_request = DispatchRequest(
        bot_id=bot_id,
        message_type=args["message_type"],
        content=args["content"],
        consumer_id=consumer.consumer_id,
        source=DispatchSource.MCP,
        chat_id=chat_id,
        thread_id=args.get("thread_id"),
        file_path=args.get("file_path"),
        thumbnail_path=args.get("thumbnail_path"),
        duration_ms=args.get("duration_ms"),
        parent_id=args.get("parent_id"),
        metadata=(
            {"at_user_ids": args.get("at_user_ids")} if args.get("at_user_ids") else {}
        ),
    )

    try:
        # 通过 MessageDispatcher 统一分发（内含幂等检查、记录、投递、审计）
        dispatcher = MessageDispatcher(ctx.registry, ctx.security, ctx.db_session)
        result = dispatcher.dispatch(dispatch_request)

        # 幂等命中时返回兼容格式（status 如实标注，不再冒充 sent）
        if result.is_idempotent_duplicate:
            return {
                "success": True,
                "message_id": result.message_id,
                "platform_message_id": "",
                "status": "duplicate_suppressed",
                "note": "60s 幂等窗口内的重复请求已被拦截；仅当首次投递成功时出现，"
                "若消息未实际送达请等待窗口过期或变更参数后重发",
            }

        return {
            "success": True,
            "message_id": result.message_id,
            "platform_message_id": result.platform_message_id,
            "status": "sent",
        }
    except DispatchError as e:
        # 将 DispatchError 转为 ValueError 保持 MCP 层现有行为
        raise ValueError(str(e))


async def publish_doc(ctx: MCPContext, args):
    api_key = args.get("api_key")
    api_secret = args.get("api_secret")
    if not api_key or not api_secret:
        raise ValueError("Authentication required for document publishing.")

    consumer = ctx.registry.authenticate_consumer(api_key, api_secret)
    if not consumer:
        raise ValueError("Invalid credentials.")

    bot_id = args["bot_id"]

    if _check_idempotency("publish_doc", args, ctx.db_session):
        logger.warning(f"Idempotency hit for publish_doc: {args.get('doc_title')}")
        return {
            "success": True,
            "doc_url": "Duplicate Request Inhibited by Idempotency Filter",
        }

    sender_service = get_sender_service()
    doc_url = sender_service.send_markdown_doc(
        bot_id, args["markdown_file"], title=args["doc_title"]
    )

    if not doc_url:
        raise ValueError(f"Publishing Failed for bot '{bot_id}'.")

    return {"success": True, "doc_url": doc_url}


async def get_status(ctx: MCPContext, args):
    # C02 安全修复：从环境变量读取，无默认值
    from ..core.auth import get_admin_token

    expected_token = get_admin_token()
    if args.get("admin_token") != expected_token:
        raise ValueError("Unauthorized")

    from sqlalchemy import func

    total_consumers = ctx.db_session.query(func.count(Consumer.id)).scalar()
    received_count = ctx.db_session.query(func.count(ReceivedMessage.id)).scalar()
    sent_count = ctx.db_session.query(func.count(SentMessage.id)).scalar()
    total_messages = (received_count or 0) + (sent_count or 0)

    return {
        "status": "Running",
        "stats": {
            "total_consumers": total_consumers,
            "total_messages": total_messages,
            "received_messages": received_count,
            "sent_messages": sent_count,
        },
    }


# --- Main ---


async def main():
    ctx = initialize_services()
    logger.info("Astra Gateway MCP Server Started.")
    server = MCPServer(ctx=ctx)
    await server.run()


if __name__ == "__main__":
    from src.core.logging_config import configure_logging

    configure_logging()
    asyncio.run(main())
