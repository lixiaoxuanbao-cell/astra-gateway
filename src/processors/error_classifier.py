"""
RPA 错误分类器

功能：对 Claude Code JSONL 事件流中的错误进行分类和分级，
为飞书推送提供结构化的错误信息。

分类域：
- api/network: API 调用异常（限流、服务不可用）
- bash: Shell 命令执行失败
- edit: 文件编辑操作失败
- mcp: MCP/飞书网关连接异常
- syntax: 其他未分类执行错误
- system: 顶级系统错误事件

设计原则：
- 纯函数，不可变数据类
- 不持有状态，每次调用独立
- 模式匹配驱动，易于扩展新规则
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ErrorClassification:
    """错误分类结果（不可变）"""

    category: str  # api / bash / edit / mcp / syntax / system
    severity: str  # critical / warning / info
    message: str  # 面向用户的友好错误描述
    suggestion: Optional[str] = None  # 建议操作


# ---------------------------------------------------------------------------
# 错误模式匹配规则表
# 每条规则: (content_substring_tuple, ErrorClassification 工厂参数)
# 匹配顺序: content 中包含任一 substring 即命中，首次命中即返回
# ---------------------------------------------------------------------------

_TOOL_RESULT_RULES: tuple[tuple[tuple[str, ...], dict], ...] = (
    (
        ("Rate limit", "503", "400"),
        {
            "category": "api",
            "severity": "warning",
            "message": "API 调用异常：请求限流或服务过载",
            "suggestion": "3 秒后自动重试",
        },
    ),
    (
        ("Exit code", "command not found"),
        {
            "category": "bash",
            "severity": "warning",
            "message": "命令执行失败",
            "suggestion": "AI 将自动重试",
        },
    ),
    (
        ("String to replace not found", "String not found", "ENOENT"),
        {
            "category": "edit",
            "severity": "warning",
            "message": "文件编辑失败：字符串未找到或文件不存在",
            "suggestion": "可查看文件当前状态",
        },
    ),
    (
        ("MCP error", "Feishu"),
        {
            "category": "mcp",
            "severity": "critical",
            "message": "外部服务连接失败：MCP 或飞书网关异常",
            "suggestion": "请检查后台服务状态",
        },
    ),
)


def classify_error(event: dict) -> Optional[ErrorClassification]:
    """根据 JSONL 事件分类错误。

    支持两种错误来源：
    1. ``tool_result`` 事件中 ``is_error=True`` 的条目
    2. 顶级 ``type=error`` 事件

    参数：
        event: JSONL 文件中的单行解析后字典

    返回：
        ErrorClassification 实例（错误事件）或 None（非错误事件）
    """
    event_type = event.get("type")

    # --- tool_result 错误 ---
    if event_type == "tool_result":
        if not event.get("is_error", False):
            return None

        content = event.get("content", "")
        if not isinstance(content, str):
            content = str(content)

        classification = _match_tool_result(content)
        if classification is not None:
            logger.debug(
                "tool_result error classified: category=%s severity=%s",
                classification.category,
                classification.severity,
            )
            return classification

        # 未匹配任何已知模式 -> syntax (info)
        logger.debug("tool_result error fell through to syntax/default")
        return ErrorClassification(
            category="syntax",
            severity="info",
            message="执行错误",
        )

    # --- 顶级 error 事件 ---
    if event_type == "error":
        error_msg = event.get("message", "")
        logger.debug("top-level error event: %s", error_msg[:200])
        return ErrorClassification(
            category="system",
            severity="critical",
            message=f"系统错误: {error_msg}",
            suggestion="请查看日志",
        )

    # 非错误事件
    return None


def _match_tool_result(content: str) -> Optional[ErrorClassification]:
    """按优先级匹配 tool_result 内容中的错误模式。

    遍历规则表，首个命中的规则决定分类结果。
    无命中时返回 None，由调用方决定默认行为。

    参数：
        content: tool_result 的 content 字段文本

    返回：
        ErrorClassification 或 None
    """
    for patterns, kwargs in _TOOL_RESULT_RULES:
        for pattern in patterns:
            if pattern in content:
                return ErrorClassification(**kwargs)

    return None
