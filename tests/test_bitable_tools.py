"""
Bitable MCP 工具单元测试（mock service，不触网）

覆盖：认证 / 必填校验 / 成功与失败返回 / push 分支 / schema 一致性。
"""

import asyncio
from unittest.mock import MagicMock

import pytest

from src.mcp.tools import bitable_tools
from src.mcp.tools.bitable_tools import (
    TOOL_NAMES,
    WRITE_TOOL_NAMES,
    tool_schemas,
)
from src.services.feishu_bitable_service import FeishuBitableError


def _mock_registry(auth_ok=True):
    registry = MagicMock()
    if auth_ok:
        consumer = MagicMock()
        consumer.consumer_id = "c1"
        registry.authenticate_consumer.return_value = consumer
    else:
        registry.authenticate_consumer.return_value = None
    return registry


@pytest.fixture
def mock_service(monkeypatch):
    """注入 mock 的 FeishuBitableService，绕过凭证解析"""
    service = MagicMock()
    monkeypatch.setitem(bitable_tools._SERVICE_CACHE, "astra", service)
    return service


_CREDS = {"api_key": "k", "api_secret": "s"}


def _run(coro):
    return asyncio.run(coro)


# ============================================================
# 认证与参数校验
# ============================================================


class TestAuth:
    def test_missing_credentials(self, mock_service):
        with pytest.raises(ValueError, match="api_key"):
            _run(
                bitable_tools.bitable_list_tables(_mock_registry(), {"app_token": "x"})
            )

    def test_invalid_credentials(self, mock_service):
        with pytest.raises(ValueError, match="认证失败"):
            _run(
                bitable_tools.bitable_list_tables(
                    _mock_registry(auth_ok=False),
                    {**_CREDS, "app_token": "x"},
                )
            )

    def test_missing_required_args(self, mock_service):
        with pytest.raises(ValueError, match="app_token"):
            _run(bitable_tools.bitable_list_tables(_mock_registry(), dict(_CREDS)))


# ============================================================
# CRUD 透传
# ============================================================


class TestCrud:
    def test_create_app_success(self, mock_service):
        mock_service.create_app.return_value = {"app": {"app_token": "t"}}
        result = _run(
            bitable_tools.bitable_create_app(
                _mock_registry(), {**_CREDS, "name": "测试表"}
            )
        )
        assert result == {"success": True, "data": {"app": {"app_token": "t"}}}
        mock_service.create_app.assert_called_once_with(name="测试表")

    def test_create_app_failure(self, mock_service):
        mock_service.create_app.side_effect = FeishuBitableError("权限不足")
        result = _run(
            bitable_tools.bitable_create_app(_mock_registry(), {**_CREDS, "name": "x"})
        )
        assert result["success"] is False
        assert "权限不足" in result["error"]

    def test_create_table_with_fields(self, mock_service):
        fields = [{"field_name": "标题", "type": 1}]
        mock_service.create_table.return_value = {"table_id": "tbl1"}
        result = _run(
            bitable_tools.bitable_create_table(
                _mock_registry(),
                {**_CREDS, "app_token": "a", "name": "n", "fields": fields},
            )
        )
        assert result["success"] is True
        mock_service.create_table.assert_called_once_with(
            app_token="a", name="n", fields=fields
        )

    def test_list_records_optional_params(self, mock_service):
        mock_service.list_records.return_value = {"items": []}
        result = _run(
            bitable_tools.bitable_list_records(
                _mock_registry(),
                {**_CREDS, "app_token": "a", "table_id": "t", "page_size": 20},
            )
        )
        assert result["success"] is True
        mock_service.list_records.assert_called_once_with(
            app_token="a", table_id="t", page_size=20
        )

    def test_search_records(self, mock_service):
        mock_service.search_records.return_value = {"total": 0}
        flt = {"conjunction": "and", "conditions": []}
        result = _run(
            bitable_tools.bitable_search_records(
                _mock_registry(),
                {**_CREDS, "app_token": "a", "table_id": "t", "filter": flt},
            )
        )
        assert result["success"] is True
        mock_service.search_records.assert_called_once_with(
            app_token="a", table_id="t", filter_=flt
        )

    def test_create_field(self, mock_service):
        mock_service.create_field.return_value = {"field": {"field_id": "f1"}}
        result = _run(
            bitable_tools.bitable_create_field(
                _mock_registry(),
                {
                    **_CREDS,
                    "app_token": "a",
                    "table_id": "t",
                    "field_name": "状态",
                    "field_type": 3,
                },
            )
        )
        assert result["success"] is True
        mock_service.create_field.assert_called_once_with(
            app_token="a", table_id="t", field_name="状态", field_type=3
        )

    def test_delete_record(self, mock_service):
        mock_service.delete_record.return_value = {}
        result = _run(
            bitable_tools.bitable_delete_record(
                _mock_registry(),
                {**_CREDS, "app_token": "a", "table_id": "t", "record_id": "r1"},
            )
        )
        assert result["success"] is True

    def test_bot_id_selects_service(self, mock_service, monkeypatch):
        other = MagicMock()
        monkeypatch.setitem(bitable_tools._SERVICE_CACHE, "ops", other)
        _run(
            bitable_tools.bitable_get_app(
                _mock_registry(), {**_CREDS, "app_token": "x", "bot_id": "ops"}
            )
        )
        other.get_app.assert_called_once_with(app_token="x")
        mock_service.get_app.assert_not_called()


# ============================================================
# 推送
# ============================================================


class TestPush:
    def test_push_table_card(self, mock_service):
        mock_service.push_table_card.return_value = {"message_id": "om1"}
        result = _run(
            bitable_tools.bitable_push_card(
                _mock_registry(),
                {**_CREDS, "app_token": "a", "table_id": "t", "chat_id": "oc1"},
            )
        )
        assert result["success"] is True
        mock_service.push_table_card.assert_called_once_with(
            chat_id="oc1", app_token="a", table_id="t", title=None
        )

    def test_push_record_card(self, mock_service):
        mock_service.push_record_card.return_value = {"message_id": "om2"}
        result = _run(
            bitable_tools.bitable_push_card(
                _mock_registry(),
                {
                    **_CREDS,
                    "app_token": "a",
                    "table_id": "t",
                    "chat_id": "oc1",
                    "record_id": "r1",
                    "fields": {"f": "v"},
                    "title": "新记录",
                },
            )
        )
        assert result["success"] is True
        mock_service.push_record_card.assert_called_once_with(
            chat_id="oc1",
            app_token="a",
            table_id="t",
            record_id="r1",
            fields={"f": "v"},
            title="新记录",
        )
        mock_service.push_table_card.assert_not_called()

    def test_push_failure(self, mock_service):
        mock_service.push_table_card.side_effect = FeishuBitableError("推送失败")
        result = _run(
            bitable_tools.bitable_push_card(
                _mock_registry(),
                {**_CREDS, "app_token": "a", "table_id": "t", "chat_id": "oc1"},
            )
        )
        assert result["success"] is False

    def test_push_missing_chat_id(self, mock_service):
        with pytest.raises(ValueError, match="chat_id"):
            _run(
                bitable_tools.bitable_push_card(
                    _mock_registry(), {**_CREDS, "app_token": "a", "table_id": "t"}
                )
            )


# ============================================================
# 注册一致性
# ============================================================


class TestRegistry:
    def test_schemas_match_tool_names(self):
        schemas = tool_schemas()
        assert set(schemas) == set(TOOL_NAMES)
        assert len(TOOL_NAMES) == 17
        assert len(WRITE_TOOL_NAMES) == 12

    def test_every_tool_has_async_func(self):
        for name in TOOL_NAMES:
            func = getattr(bitable_tools, name, None)
            assert func is not None, f"缺少工具函数: {name}"
            assert asyncio.iscoroutinefunction(func), f"{name} 不是协程函数"

    def test_write_tools_subset(self):
        assert WRITE_TOOL_NAMES <= TOOL_NAMES
