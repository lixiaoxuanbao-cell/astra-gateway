"""
error_classifier 模块单元测试

覆盖范围：
- tool_result 错误的五大分类 (api / bash / edit / mcp / syntax)
- 顶级 error 事件 -> system
- 非错误事件 -> None
- 边界情况（空 content、非字符串 content）
"""

from __future__ import annotations

import pytest

from src.processors.error_classifier import classify_error

# ===================================================================
# tool_result: api/network
# ===================================================================


class TestAPINetworkErrors:
    """API/网络错误分类测试"""

    @pytest.mark.parametrize(
        "content",
        [
            "Rate limit exceeded, please retry after 3s",
            "Error: HTTP 503 Service Unavailable",
            "Bad request: 400 invalid input",
        ],
        ids=["rate_limit", "503", "400"],
    )
    def test_api_error_patterns(self, content: str) -> None:
        event = _make_tool_result(content)
        result = classify_error(event)

        assert result is not None
        assert result.category == "api"
        assert result.severity == "warning"
        assert "API" in result.message
        assert result.suggestion is not None

    def test_rate_limit_message_contains_retry_hint(self) -> None:
        event = _make_tool_result("Rate limit exceeded")
        result = classify_error(event)

        assert result is not None
        assert "重试" in result.suggestion


# ===================================================================
# tool_result: bash
# ===================================================================


class TestBashErrors:
    """Bash 命令执行错误分类测试"""

    @pytest.mark.parametrize(
        "content",
        [
            "Exit code 127",
            "command not found: xyz",
        ],
        ids=["exit_code", "command_not_found"],
    )
    def test_bash_error_patterns(self, content: str) -> None:
        event = _make_tool_result(content)
        result = classify_error(event)

        assert result is not None
        assert result.category == "bash"
        assert result.severity == "warning"


# ===================================================================
# tool_result: edit
# ===================================================================


class TestEditErrors:
    """文件编辑错误分类测试"""

    @pytest.mark.parametrize(
        "content",
        [
            "String to replace not found in file",
            "String not found: the target text does not exist",
            "ENOENT: no such file or directory",
        ],
        ids=["string_to_replace", "string_not_found", "enoent"],
    )
    def test_edit_error_patterns(self, content: str) -> None:
        event = _make_tool_result(content)
        result = classify_error(event)

        assert result is not None
        assert result.category == "edit"
        assert result.severity == "warning"
        assert "文件编辑失败" in result.message


# ===================================================================
# tool_result: mcp
# ===================================================================


class TestMCPErrors:
    """MCP/飞书网关错误分类测试"""

    @pytest.mark.parametrize(
        "content",
        [
            "MCP error: connection refused",
            "Feishu Delivery Error: timeout",
        ],
        ids=["mcp_error", "feishu_error"],
    )
    def test_mcp_error_patterns(self, content: str) -> None:
        event = _make_tool_result(content)
        result = classify_error(event)

        assert result is not None
        assert result.category == "mcp"
        assert result.severity == "critical"
        assert "外部服务连接失败" in result.message


# ===================================================================
# tool_result: syntax (fallback)
# ===================================================================


class TestSyntaxFallback:
    """未匹配已知模式的错误 -> syntax / info"""

    def test_unknown_error_falls_to_syntax(self) -> None:
        event = _make_tool_result("no such table: users")
        result = classify_error(event)

        assert result is not None
        assert result.category == "syntax"
        assert result.severity == "info"
        assert result.suggestion is None

    def test_undefined_variable_falls_to_syntax(self) -> None:
        event = _make_tool_result("undefined is not a function")
        result = classify_error(event)

        assert result is not None
        assert result.category == "syntax"


# ===================================================================
# 顶级 error 事件 -> system / critical
# ===================================================================


class TestSystemErrors:
    """顶级 error 事件分类测试"""

    def test_top_level_error_event(self) -> None:
        event = {"type": "error", "message": "Session expired"}
        result = classify_error(event)

        assert result is not None
        assert result.category == "system"
        assert result.severity == "critical"
        assert "Session expired" in result.message
        assert result.suggestion == "请查看日志"

    def test_top_level_error_empty_message(self) -> None:
        event = {"type": "error"}
        result = classify_error(event)

        assert result is not None
        assert result.category == "system"
        assert result.severity == "critical"


# ===================================================================
# 非错误事件 -> None
# ===================================================================


class TestNonErrorEvents:
    """非错误事件应返回 None"""

    def test_tool_result_without_error(self) -> None:
        event = {"type": "tool_result", "content": "ok", "is_error": False}
        assert classify_error(event) is None

    def test_tool_result_missing_is_error(self) -> None:
        event = {"type": "tool_result", "content": "ok"}
        assert classify_error(event) is None

    def test_assistant_event(self) -> None:
        event = {"type": "assistant", "message": {"role": "assistant"}}
        assert classify_error(event) is None

    def test_user_event(self) -> None:
        event = {"type": "user", "message": {"role": "user"}}
        assert classify_error(event) is None

    def test_system_event_not_error(self) -> None:
        event = {"type": "system", "subtype": "turn_duration"}
        assert classify_error(event) is None


# ===================================================================
# 边界情况
# ===================================================================


class TestEdgeCases:
    """边界情况处理"""

    def test_empty_content_string(self) -> None:
        event = _make_tool_result("")
        result = classify_error(event)

        assert result is not None
        assert result.category == "syntax"
        assert result.severity == "info"

    def test_non_string_content(self) -> None:
        """content 为列表时应转为字符串后匹配"""
        event = {
            "type": "tool_result",
            "is_error": True,
            "content": [{"text": "Rate limit exceeded"}],
        }
        result = classify_error(event)

        assert result is not None
        # str([{"text": "Rate limit exceeded"}]) 包含 "Rate limit"
        assert result.category == "api"

    def test_immutability(self) -> None:
        """ErrorClassification 应为 frozen dataclass"""
        event = _make_tool_result("Rate limit")
        result = classify_error(event)
        assert result is not None

        with pytest.raises(AttributeError):
            result.category = "bash"  # type: ignore[misc]


# ===================================================================
# 辅助函数
# ===================================================================


def _make_tool_result(content: str, is_error: bool = True) -> dict:
    """构造 tool_result 错误事件的辅助函数"""
    return {
        "type": "tool_result",
        "is_error": is_error,
        "content": content,
    }
