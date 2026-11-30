"""
飞书多维表格 MCP 工具

表格 / 字段 / 记录 CRUD + 卡片推送。
认证沿用 consumer api_key/api_secret（与 bot_tools 一致）；
工具以 bot_id 选择飞书应用凭证（默认 astra）。
"""

import logging
from typing import Any, Dict, Optional

from src.core.registry import ConsumerRegistry

from .bot_tools import _authenticate

logger = logging.getLogger(__name__)

_DEFAULT_BOT = "astra"

# 模块级服务缓存（按 bot_id），避免重复构建 lark client
_SERVICE_CACHE: Dict[str, Any] = {}

# 需要幂等防重的写操作（mcp_server dispatch 层使用）
WRITE_TOOL_NAMES = frozenset(
    {
        "bitable_create_app",
        "bitable_create_table",
        "bitable_update_table",
        "bitable_delete_table",
        "bitable_create_field",
        "bitable_update_field",
        "bitable_delete_field",
        "bitable_create_record",
        "bitable_batch_create_records",
        "bitable_update_record",
        "bitable_delete_record",
        "bitable_push_card",
    }
)

# 全部工具名（mcp_server dispatch 使用）
TOOL_NAMES = frozenset(
    WRITE_TOOL_NAMES
    | {
        "bitable_get_app",
        "bitable_list_tables",
        "bitable_list_fields",
        "bitable_list_records",
        "bitable_search_records",
    }
)


def _get_service(bot_id: str):
    """按 bot_id 获取（并缓存）FeishuBitableService"""
    from src.services.feishu_bitable_service import FeishuBitableService

    if bot_id not in _SERVICE_CACHE:
        _SERVICE_CACHE[bot_id] = FeishuBitableService(bot_id=bot_id)
    return _SERVICE_CACHE[bot_id]


def _require(args: Dict[str, Any], *names: str) -> None:
    """必填参数校验，缺失即报错（fail fast）"""
    missing = [n for n in names if not args.get(n)]
    if missing:
        raise ValueError(f"缺少必填参数: {', '.join(missing)}")


async def _invoke(
    registry: ConsumerRegistry,
    args: Dict[str, Any],
    method: str,
    required: tuple,
    optional: tuple = (),
    rename: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """统一工具执行：认证 → 参数提取 → 调服务 → 结构化返回。

    rename: MCP 参数名 → service 方法参数名（如 filter → filter_）。
    """
    from src.services.feishu_bitable_service import FeishuBitableError

    _authenticate(registry, args)
    _require(args, *required)
    rename = rename or {}

    kwargs: Dict[str, Any] = {rename.get(k, k): args[k] for k in required}
    for k in optional:
        if args.get(k) is not None:
            kwargs[rename.get(k, k)] = args[k]

    service = _get_service(args.get("bot_id", _DEFAULT_BOT))
    try:
        data = getattr(service, method)(**kwargs)
        return {"success": True, "data": data}
    except FeishuBitableError as exc:
        logger.error("bitable 工具 %s 失败: %s", method, exc)
        return {"success": False, "error": str(exc)}


# ============================================================
# 多维表格 App
# ============================================================


async def bitable_create_app(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """创建多维表格 App"""
    return await _invoke(registry, args, "create_app", ("name",))


async def bitable_get_app(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """获取多维表格元信息"""
    return await _invoke(registry, args, "get_app", ("app_token",))


# ============================================================
# 数据表
# ============================================================


async def bitable_list_tables(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """列出数据表"""
    return await _invoke(registry, args, "list_tables", ("app_token",), ("page_token",))


async def bitable_create_table(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """创建数据表（可带字段定义）"""
    return await _invoke(
        registry, args, "create_table", ("app_token", "name"), ("fields",)
    )


async def bitable_update_table(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """重命名数据表"""
    return await _invoke(
        registry, args, "update_table", ("app_token", "table_id", "name")
    )


async def bitable_delete_table(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """删除数据表（不可恢复）"""
    return await _invoke(registry, args, "delete_table", ("app_token", "table_id"))


# ============================================================
# 字段
# ============================================================


async def bitable_list_fields(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """列出字段"""
    return await _invoke(
        registry, args, "list_fields", ("app_token", "table_id"), ("page_token",)
    )


async def bitable_create_field(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """创建字段（type: 1文本 2数字 3单选 4多选 5日期 7复选框 15超链接 17附件...）"""
    return await _invoke(
        registry,
        args,
        "create_field",
        ("app_token", "table_id", "field_name", "field_type"),
        ("property",),
    )


async def bitable_update_field(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """更新字段（名称/类型属性）"""
    return await _invoke(
        registry,
        args,
        "update_field",
        ("app_token", "table_id", "field_id"),
        ("field_name", "property"),
    )


async def bitable_delete_field(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """删除字段（连同数据，不可恢复）"""
    return await _invoke(
        registry, args, "delete_field", ("app_token", "table_id", "field_id")
    )


# ============================================================
# 记录
# ============================================================


async def bitable_list_records(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """翻页列出记录"""
    return await _invoke(
        registry,
        args,
        "list_records",
        ("app_token", "table_id"),
        ("page_size", "page_token"),
    )


async def bitable_search_records(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """按条件搜索记录（filter/sort 见飞书 records/search）"""
    return await _invoke(
        registry,
        args,
        "search_records",
        ("app_token", "table_id"),
        ("filter", "sort", "page_size", "page_token"),
        rename={"filter": "filter_"},
    )


async def bitable_create_record(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """创建单条记录"""
    return await _invoke(
        registry, args, "create_record", ("app_token", "table_id", "fields")
    )


async def bitable_batch_create_records(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """批量创建记录（单次上限 1000 条）"""
    return await _invoke(
        registry,
        args,
        "batch_create_records",
        ("app_token", "table_id", "records"),
    )


async def bitable_update_record(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """更新单条记录"""
    return await _invoke(
        registry,
        args,
        "update_record",
        ("app_token", "table_id", "record_id", "fields"),
    )


async def bitable_delete_record(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """删除单条记录"""
    return await _invoke(
        registry, args, "delete_record", ("app_token", "table_id", "record_id")
    )


# ============================================================
# 推送
# ============================================================


async def bitable_push_card(
    registry: ConsumerRegistry, args: Dict[str, Any]
) -> Dict[str, Any]:
    """推送表格/记录摘要卡片到飞书会话（含深链）"""
    from src.services.feishu_bitable_service import FeishuBitableError

    _authenticate(registry, args)
    _require(args, "app_token", "table_id", "chat_id")

    app_token = args["app_token"]
    table_id = args["table_id"]
    record_id = args.get("record_id")
    service = _get_service(args.get("bot_id", _DEFAULT_BOT))
    try:
        if record_id:
            data = service.push_record_card(
                chat_id=args["chat_id"],
                app_token=app_token,
                table_id=table_id,
                record_id=record_id,
                fields=args.get("fields"),
                title=args.get("title"),
            )
        else:
            data = service.push_table_card(
                chat_id=args["chat_id"],
                app_token=app_token,
                table_id=table_id,
                title=args.get("title"),
            )
        return {"success": True, "data": data}
    except FeishuBitableError as exc:
        logger.error("bitable_push_card 失败: %s", exc)
        return {"success": False, "error": str(exc)}


# ============================================================
# 工具 schema（供 mcp_server 注册 tools/list）
# ============================================================

_CRED_PROPS = {
    "api_key": {"type": "string"},
    "api_secret": {"type": "string"},
    "bot_id": {
        "type": "string",
        "description": "使用哪个 bot 的飞书应用凭证（默认 astra）",
    },
}


def _schema(desc: str, props: Dict[str, Any], required: list) -> Dict[str, Any]:
    merged = {**_CRED_PROPS, **props}
    return {
        "name": "",
        "description": desc,
        "inputSchema": {
            "type": "object",
            "properties": merged,
            "required": ["api_key", "api_secret"] + required,
        },
    }


def tool_schemas() -> Dict[str, Dict[str, Any]]:
    """返回工具名 → schema 映射（name 字段在注册时填充）"""

    def _P(t, d=None):
        return {"type": t, **({"description": d} if d else {})}

    defs = {
        "bitable_create_app": _schema(
            "创建飞书多维表格 App", {"name": _P("string", "多维表格名称")}, ["name"]
        ),
        "bitable_get_app": _schema(
            "获取多维表格元信息",
            {"app_token": _P("string", "多维表格 app_token")},
            ["app_token"],
        ),
        "bitable_list_tables": _schema(
            "列出多维表格下的数据表",
            {"app_token": _P("string"), "page_token": _P("string", "分页标记")},
            ["app_token"],
        ),
        "bitable_create_table": _schema(
            "创建数据表（可带字段定义）",
            {
                "app_token": _P("string"),
                "name": _P("string", "数据表名"),
                "fields": {
                    "type": "array",
                    "description": "字段定义 [{field_name, type}]，缺省建默认字段",
                    "items": {"type": "object"},
                },
            },
            ["app_token", "name"],
        ),
        "bitable_update_table": _schema(
            "重命名数据表",
            {"app_token": _P("string"), "table_id": _P("string"), "name": _P("string")},
            ["app_token", "table_id", "name"],
        ),
        "bitable_delete_table": _schema(
            "删除数据表（不可恢复）",
            {"app_token": _P("string"), "table_id": _P("string")},
            ["app_token", "table_id"],
        ),
        "bitable_list_fields": _schema(
            "列出数据表字段",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "page_token": _P("string"),
            },
            ["app_token", "table_id"],
        ),
        "bitable_create_field": _schema(
            "创建字段（type: 1文本 2数字 3单选 4多选 5日期 7复选框 15超链接 17附件）",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "field_name": _P("string"),
                "field_type": _P("integer", "字段类型编码"),
                "property": {"type": "object", "description": "类型专属配置（如选项）"},
            },
            ["app_token", "table_id", "field_name", "field_type"],
        ),
        "bitable_update_field": _schema(
            "更新字段",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "field_id": _P("string"),
                "field_name": _P("string"),
                "property": {"type": "object"},
            },
            ["app_token", "table_id", "field_id"],
        ),
        "bitable_delete_field": _schema(
            "删除字段（连同数据）",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "field_id": _P("string"),
            },
            ["app_token", "table_id", "field_id"],
        ),
        "bitable_list_records": _schema(
            "翻页列出记录",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "page_size": _P("integer", "默认 100"),
                "page_token": _P("string"),
            },
            ["app_token", "table_id"],
        ),
        "bitable_search_records": _schema(
            "按条件搜索记录",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "filter": {
                    "type": "object",
                    "description": "{'conjunction':'and','conditions':[{field_name,operator,value}]}",
                },
                "sort": {"type": "array", "items": {"type": "object"}},
                "page_size": _P("integer"),
                "page_token": _P("string"),
            },
            ["app_token", "table_id"],
        ),
        "bitable_create_record": _schema(
            "创建单条记录",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "fields": {
                    "type": "object",
                    "description": "字段名 → 值",
                },
            },
            ["app_token", "table_id", "fields"],
        ),
        "bitable_batch_create_records": _schema(
            "批量创建记录（上限 1000 条）",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "records": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "字段名 → 值 的 dict 列表",
                },
            },
            ["app_token", "table_id", "records"],
        ),
        "bitable_update_record": _schema(
            "更新单条记录",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "record_id": _P("string"),
                "fields": {"type": "object"},
            },
            ["app_token", "table_id", "record_id", "fields"],
        ),
        "bitable_delete_record": _schema(
            "删除单条记录",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "record_id": _P("string"),
            },
            ["app_token", "table_id", "record_id"],
        ),
        "bitable_push_card": _schema(
            "推送表格/记录摘要卡片到飞书会话（含深链；带 record_id 推记录卡）",
            {
                "app_token": _P("string"),
                "table_id": _P("string"),
                "chat_id": _P("string", "目标会话"),
                "record_id": _P("string", "缺省推表格卡"),
                "fields": {
                    "type": "object",
                    "description": "记录卡字段（缺省自动反查）",
                },
                "title": _P("string"),
            },
            ["app_token", "table_id", "chat_id"],
        ),
    }
    return {name: {**sch, "name": name} for name, sch in defs.items()}
