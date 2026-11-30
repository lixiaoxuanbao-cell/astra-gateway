"""
BitableApi 单元测试（mock lark client，不触网）

覆盖：响应解包 / 模型转换 / 参数校验 / 各资源方法的请求构造。
"""

import threading
from unittest.mock import MagicMock

import pytest

from src.services.channels.feishu.bitable_api import (
    BitableApi,
    FeishuBitableApiError,
    _to_plain,
)


class _FakeResponse:
    """模拟 lark SDK 响应对象"""

    def __init__(self, ok=True, code=0, msg="success", data=None):
        self._ok = ok
        self.code = code
        self.msg = msg
        self.data = data

    def success(self):
        return self._ok


class _FakeRateLimiter:
    def wait(self):
        pass


class _FakeTokenManager:
    """模拟 TokenManager：只提供 BitableApi 依赖的三件套"""

    def __init__(self, response=None):
        self.rate_limiter = _FakeRateLimiter()
        self.lock = threading.RLock()
        self.client = MagicMock()
        # 默认所有端点返回同一响应，测试里按需覆盖
        self.client.bitable.v1.app.create.return_value = response or _FakeResponse(
            data={"app": {"app_token": "bascnTest"}}
        )


@pytest.fixture
def tm():
    return _FakeTokenManager()


@pytest.fixture
def api(tm):
    return BitableApi(tm)


# ============================================================
# _to_plain / _unwrap
# ============================================================


class TestHelpers:
    def test_to_plain_scalars(self):
        assert _to_plain("a") == "a"
        assert _to_plain(1) == 1
        assert _to_plain(None) is None
        assert _to_plain(True) is True

    def test_to_plain_nested(self):
        class Inner:
            def __init__(self):
                self.b = [1, {"c": None, "d": "e"}]

        class Outer:
            def __init__(self):
                self.a = Inner()
                self.skip = None  # None 值应被剔除

        assert _to_plain(Outer()) == {"a": {"b": [1, {"d": "e"}]}}

    def test_unwrap_error_raises(self):
        from src.services.channels.feishu.bitable_api import _unwrap

        resp = _FakeResponse(ok=False, code=91403, msg="no permission")
        with pytest.raises(FeishuBitableApiError) as e:
            _unwrap(resp, "ctx")
        assert e.value.code == 91403
        assert "ctx" in str(e.value)

    def test_unwrap_success(self):
        from src.services.channels.feishu.bitable_api import _unwrap

        class M:
            def __init__(self):
                self.x = 1

        assert _unwrap(_FakeResponse(data=M()), "ctx") == {"x": 1}
        assert _unwrap(_FakeResponse(data=None), "ctx") == {}


# ============================================================
# App
# ============================================================


class TestApp:
    def test_create_app(self, api, tm):
        tm.client.bitable.v1.app.create.return_value = _FakeResponse(
            data={"app": {"app_token": "bascnX", "name": "n"}}
        )
        result = api.create_app("n")
        assert result["app"]["app_token"] == "bascnX"
        tm.client.bitable.v1.app.create.assert_called_once()

    def test_create_app_with_folder(self, api, tm):
        api.create_app("n", folder_token="fldX")
        req = tm.client.bitable.v1.app.create.call_args[0][0]
        assert req.body.folder_token == "fldX"

    def test_get_app(self, api, tm):
        tm.client.bitable.v1.app.get.return_value = _FakeResponse(data={"app": {}})
        api.get_app("bascnX")
        req = tm.client.bitable.v1.app.get.call_args[0][0]
        assert req.app_token == "bascnX"


# ============================================================
# 数据表
# ============================================================


class TestTables:
    def test_list_tables(self, api, tm):
        tm.client.bitable.v1.app_table.list.return_value = _FakeResponse(
            data={"items": [{"table_id": "tbl1"}], "has_more": False}
        )
        result = api.list_tables("bascnX")
        assert result["items"][0]["table_id"] == "tbl1"

    def test_create_table_with_fields(self, api, tm):
        tm.client.bitable.v1.app_table.create.return_value = _FakeResponse(
            data={"table_id": "tbl1", "name": "表"}
        )
        result = api.create_table(
            "bascnX", "表", fields=[{"field_name": "标题", "type": 1}]
        )
        assert result["table_id"] == "tbl1"
        req = tm.client.bitable.v1.app_table.create.call_args[0][0]
        assert req.body.table.name == "表"
        assert req.body.table.fields[0].field_name == "标题"

    def test_update_and_delete_table(self, api, tm):
        tm.client.bitable.v1.app_table.patch.return_value = _FakeResponse(data={})
        api.update_table("bascnX", "tbl1", "新名")
        req = tm.client.bitable.v1.app_table.patch.call_args[0][0]
        assert req.table_id == "tbl1"
        assert req.body.name == "新名"

        tm.client.bitable.v1.app_table.delete.return_value = _FakeResponse(data={})
        api.delete_table("bascnX", "tbl1")
        req = tm.client.bitable.v1.app_table.delete.call_args[0][0]
        assert req.table_id == "tbl1"


# ============================================================
# 字段
# ============================================================


class TestFields:
    def test_list_fields(self, api, tm):
        tm.client.bitable.v1.app_table_field.list.return_value = _FakeResponse(
            data={"items": [{"field_name": "f", "field_id": "fld1", "type": 1}]}
        )
        result = api.list_fields("bascnX", "tbl1")
        assert result["items"][0]["field_id"] == "fld1"

    def test_create_field(self, api, tm):
        tm.client.bitable.v1.app_table_field.create.return_value = _FakeResponse(
            data={"field": {"field_id": "fld1"}}
        )
        api.create_field(
            "bascnX", "tbl1", "状态", 3, property_={"options": [{"name": "开"}]}
        )
        req = tm.client.bitable.v1.app_table_field.create.call_args[0][0]
        assert req.body.field_name == "状态"
        assert req.body.type == 3
        assert req.body.property.options[0].name == "开"

    def test_update_field_requires_payload(self, api):
        with pytest.raises(FeishuBitableApiError):
            api.update_field("bascnX", "tbl1", "fld1")

    def test_update_and_delete_field(self, api, tm):
        tm.client.bitable.v1.app_table_field.update.return_value = _FakeResponse(
            data={"field": {}}
        )
        api.update_field("bascnX", "tbl1", "fld1", field_name="新名")
        req = tm.client.bitable.v1.app_table_field.update.call_args[0][0]
        assert req.field_id == "fld1"
        assert req.body.field_name == "新名"

        tm.client.bitable.v1.app_table_field.delete.return_value = _FakeResponse(
            data={}
        )
        api.delete_field("bascnX", "tbl1", "fld1")
        assert tm.client.bitable.v1.app_table_field.delete.called


# ============================================================
# 记录
# ============================================================


class TestRecords:
    def test_list_records_pagination(self, api, tm):
        tm.client.bitable.v1.app_table_record.list.return_value = _FakeResponse(
            data={"items": [], "has_more": True, "page_token": "pt2"}
        )
        result = api.list_records("bascnX", "tbl1", page_token="pt1")
        assert result["page_token"] == "pt2"
        req = tm.client.bitable.v1.app_table_record.list.call_args[0][0]
        assert req.page_token == "pt1"

    def test_search_records_filter(self, api, tm):
        tm.client.bitable.v1.app_table_record.search.return_value = _FakeResponse(
            data={"items": [{"record_id": "rec1"}], "total": 1}
        )
        result = api.search_records(
            "bascnX",
            "tbl1",
            filter_={
                "conjunction": "and",
                "conditions": [{"field_name": "f", "operator": "is", "value": ["v"]}],
            },
        )
        assert result["total"] == 1
        req = tm.client.bitable.v1.app_table_record.search.call_args[0][0]
        assert req.body.filter.conditions[0].field_name == "f"

    def test_create_and_update_record(self, api, tm):
        tm.client.bitable.v1.app_table_record.create.return_value = _FakeResponse(
            data={"record": {"record_id": "rec1"}}
        )
        result = api.create_record("bascnX", "tbl1", {"f": "v"})
        assert result["record"]["record_id"] == "rec1"
        req = tm.client.bitable.v1.app_table_record.create.call_args[0][0]
        assert req.body.fields["f"] == "v"

        tm.client.bitable.v1.app_table_record.update.return_value = _FakeResponse(
            data={"record": {"record_id": "rec1"}}
        )
        api.update_record("bascnX", "tbl1", "rec1", {"f": "v2"})
        req = tm.client.bitable.v1.app_table_record.update.call_args[0][0]
        assert req.record_id == "rec1"

    def test_delete_record(self, api, tm):
        tm.client.bitable.v1.app_table_record.delete.return_value = _FakeResponse(
            data={}
        )
        api.delete_record("bascnX", "tbl1", "rec1")
        req = tm.client.bitable.v1.app_table_record.delete.call_args[0][0]
        assert req.record_id == "rec1"

    def test_batch_create_records(self, api, tm):
        tm.client.bitable.v1.app_table_record.batch_create.return_value = _FakeResponse(
            data={"records": [{"record_id": "rec1"}]}
        )
        result = api.batch_create_records("bascnX", "tbl1", [{"f": "1"}, {"f": "2"}])
        assert len(result["records"]) == 1
        req = tm.client.bitable.v1.app_table_record.batch_create.call_args[0][0]
        assert len(req.body.records) == 2

    def test_batch_create_records_empty(self, api):
        with pytest.raises(FeishuBitableApiError):
            api.batch_create_records("bascnX", "tbl1", [])

    def test_batch_create_records_over_limit(self, api):
        with pytest.raises(FeishuBitableApiError, match="1000"):
            api.batch_create_records("bascnX", "tbl1", [{"f": i} for i in range(1001)])


# ============================================================
# 失败传播
# ============================================================


class TestErrors:
    def test_api_error_propagates(self, api, tm):
        tm.client.bitable.v1.app_table.list.return_value = _FakeResponse(
            ok=False, code=91403, msg="Forbidden"
        )
        with pytest.raises(FeishuBitableApiError) as e:
            api.list_tables("bascnX")
        assert e.value.code == 91403
