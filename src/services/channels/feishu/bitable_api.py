"""
飞书 API 客户端 — 多维表格（Bitable）API

多维表格 / 数据表 / 字段 / 记录的 REST 封装。
依赖 TokenManager 提供的基础设施（lark client / 限流 / 锁）。

与 message_api.py 同层：纯传输，不含业务编排。
"""

import logging
from typing import Any, Dict, List, Optional

from lark_oapi.api.bitable.v1 import (
    AppTableField,
    AppTableRecord,
    BatchCreateAppTableRecordRequest,
    BatchCreateAppTableRecordRequestBody,
    CreateAppRequest,
    CreateAppTableFieldRequest,
    CreateAppTableRecordRequest,
    CreateAppTableRequest,
    CreateAppTableRequestBody,
    DeleteAppTableFieldRequest,
    DeleteAppTableRecordRequest,
    DeleteAppTableRequest,
    GetAppRequest,
    ListAppTableFieldRequest,
    ListAppTableRecordRequest,
    ListAppTableRequest,
    PatchAppTableRequest,
    PatchAppTableRequestBody,
    ReqApp,
    SearchAppTableRecordRequest,
    SearchAppTableRecordRequestBody,
    UpdateAppTableFieldRequest,
    UpdateAppTableRecordRequest,
)

from .utils.retry import retry

logger = logging.getLogger(__name__)

# 常用字段类型（飞书 Bitable field type 编码），供上层做入参校验/提示
FIELD_TYPES: Dict[int, str] = {
    1: "多行文本",
    2: "数字",
    3: "单选",
    4: "多选",
    5: "日期",
    7: "复选框",
    11: "人员",
    13: "电话",
    15: "超链接",
    17: "附件",
    18: "单向关联",
    19: "查找引用",
    20: "公式",
    21: "双向关联",
    22: "地理位置",
    23: "群组",
    1001: "创建时间",
    1002: "最后更新时间",
    1003: "创建人",
    1004: "修改人",
    1005: "自动编号",
}

DEFAULT_PAGE_SIZE = 100


class FeishuBitableApiError(Exception):
    """飞书 Bitable API 调用错误（携带错误码）"""

    def __init__(self, code: Any, msg: str, context: str = ""):
        self.code = code
        self.msg = msg
        self.context = context
        super().__init__(f"[bitable] {context} 失败: {code} - {msg}")


def _to_plain(obj: Any) -> Any:
    """递归把 lark SDK 响应模型转为纯 dict/list（可直接 JSON 序列化）"""
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, (list, tuple)):
        return [_to_plain(i) for i in obj]
    if hasattr(obj, "__dict__"):
        return {k: _to_plain(v) for k, v in vars(obj).items() if v is not None}
    return obj


def _unwrap(response: Any, context: str) -> Dict[str, Any]:
    """统一响应解包：失败抛 FeishuBitableApiError，成功返回纯 dict。

    注意：部分接口（如 delete_table）成功响应无 data 属性，用 getattr 兜底。
    """
    if not response.success():
        raise FeishuBitableApiError(response.code, response.msg, context)
    data = getattr(response, "data", None)
    return _to_plain(data) if data is not None else {}


class BitableApi:
    """
    飞书多维表格 API

    通过组合持有 TokenManager 实例来访问基础设施。
    所有方法失败时抛 FeishuBitableApiError，不返回 None。
    """

    def __init__(self, token_manager):
        self._tm = token_manager

    # ------------------------------------------------------------------
    # 多维表格 App
    # ------------------------------------------------------------------

    @retry(max_attempts=3)
    def create_app(
        self, name: str, folder_token: Optional[str] = None
    ) -> Dict[str, Any]:
        """创建多维表格 App，返回 {"app": {...含 app_token}}"""
        app = ReqApp({"name": name})
        if folder_token:
            app.folder_token = folder_token
        request = CreateAppRequest.builder().request_body(app).build()
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app.create(request)
        return _unwrap(response, "create_app")

    @retry(max_attempts=3)
    def get_app(self, app_token: str) -> Dict[str, Any]:
        """获取多维表格元信息"""
        request = GetAppRequest.builder().app_token(app_token).build()
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app.get(request)
        return _unwrap(response, "get_app")

    # ------------------------------------------------------------------
    # 数据表
    # ------------------------------------------------------------------

    @retry(max_attempts=3)
    def list_tables(
        self,
        app_token: str,
        page_size: int = DEFAULT_PAGE_SIZE,
        page_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """列出数据表，返回 {"items": [...], "has_more", "page_token"}"""
        builder = (
            ListAppTableRequest.builder().app_token(app_token).page_size(page_size)
        )
        if page_token:
            builder = builder.page_token(page_token)
        request = builder.build()
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table.list(request)
        return _unwrap(response, "list_tables")

    @retry(max_attempts=3)
    def create_table(
        self,
        app_token: str,
        name: str,
        fields: Optional[List[Dict[str, Any]]] = None,
        default_view_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建数据表（单表 create 接口）。

        fields: [{"field_name": ..., "type": 1}, ...]；缺省时飞书建默认字段。
        返回 {"table_id", "name", ...}。

        实测结论（2026-08-25，app_token DO0jbsHhBazT6esZnDocHgfGnpf）：
        batch_create 接口会忽略 tables[].fields（请求体正确但服务端不生效，
        只建默认"多行文本"），单表 create 接口的 table.fields 正常生效。
        """
        table: Dict[str, Any] = {"name": name}
        if fields:
            table["fields"] = fields
        if default_view_name:
            table["default_view_name"] = default_view_name
        body = CreateAppTableRequestBody({"table": table})
        request = (
            CreateAppTableRequest.builder()
            .app_token(app_token)
            .request_body(body)
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table.create(request)
        return _unwrap(response, "create_table")

    @retry(max_attempts=3)
    def update_table(self, app_token: str, table_id: str, name: str) -> Dict[str, Any]:
        """重命名数据表"""
        body = PatchAppTableRequestBody({"name": name})
        request = (
            PatchAppTableRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(body)
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table.patch(request)
        return _unwrap(response, "update_table")

    @retry(max_attempts=3)
    def delete_table(self, app_token: str, table_id: str) -> Dict[str, Any]:
        """删除数据表"""
        request = (
            DeleteAppTableRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table.delete(request)
        return _unwrap(response, "delete_table")

    # ------------------------------------------------------------------
    # 字段
    # ------------------------------------------------------------------

    @retry(max_attempts=3)
    def list_fields(
        self,
        app_token: str,
        table_id: str,
        page_size: int = DEFAULT_PAGE_SIZE,
        page_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """列出字段，返回 {"items": [...含 field_name/field_id/type]}"""
        builder = (
            ListAppTableFieldRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .page_size(page_size)
        )
        if page_token:
            builder = builder.page_token(page_token)
        request = builder.build()
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_field.list(request)
        return _unwrap(response, "list_fields")

    @retry(max_attempts=3)
    def create_field(
        self,
        app_token: str,
        table_id: str,
        field_name: str,
        field_type: int,
        property_: Optional[Dict[str, Any]] = None,
        ui_type: Optional[str] = None,
        description: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """创建字段。field_type 见 FIELD_TYPES；property_ 为类型专属配置。"""
        payload: Dict[str, Any] = {
            "field_name": field_name,
            "type": field_type,
        }
        if property_:
            payload["property"] = property_
        if ui_type:
            payload["ui_type"] = ui_type
        if description:
            payload["description"] = description
        request = (
            CreateAppTableFieldRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(AppTableField(payload))
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_field.create(request)
        return _unwrap(response, "create_field")

    @retry(max_attempts=3)
    def update_field(
        self,
        app_token: str,
        table_id: str,
        field_id: str,
        field_name: Optional[str] = None,
        property_: Optional[Dict[str, Any]] = None,
        description: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """更新字段（名称 / 类型属性 / 描述）"""
        payload: Dict[str, Any] = {}
        if field_name:
            payload["field_name"] = field_name
        if property_:
            payload["property"] = property_
        if description:
            payload["description"] = description
        if not payload:
            raise FeishuBitableApiError(
                -1, "至少提供 field_name / property / description 之一", "update_field"
            )
        request = (
            UpdateAppTableFieldRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .field_id(field_id)
            .request_body(AppTableField(payload))
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_field.update(request)
        return _unwrap(response, "update_field")

    @retry(max_attempts=3)
    def delete_field(
        self, app_token: str, table_id: str, field_id: str
    ) -> Dict[str, Any]:
        """删除字段"""
        request = (
            DeleteAppTableFieldRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .field_id(field_id)
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_field.delete(request)
        return _unwrap(response, "delete_field")

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------

    @retry(max_attempts=3)
    def list_records(
        self,
        app_token: str,
        table_id: str,
        page_size: int = DEFAULT_PAGE_SIZE,
        page_token: Optional[str] = None,
        view_id: Optional[str] = None,
        field_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """翻页列出记录，返回 {"items": [...], "has_more", "page_token", "total"}"""
        builder = (
            ListAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .page_size(page_size)
        )
        if page_token:
            builder = builder.page_token(page_token)
        if view_id:
            builder = builder.view_id(view_id)
        if field_names:
            builder = builder.field_names(field_names)
        request = builder.build()
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_record.list(request)
        return _unwrap(response, "list_records")

    @retry(max_attempts=3)
    def search_records(
        self,
        app_token: str,
        table_id: str,
        filter_: Optional[Dict[str, Any]] = None,
        sort: Optional[List[Dict[str, Any]]] = None,
        field_names: Optional[List[str]] = None,
        view_id: Optional[str] = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        page_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """按条件搜索记录。

        filter_: {"conjunction": "and", "conditions": [
            {"field_name": ..., "operator": "=", "value": [...]}]}
        sort: [{"field_name": ..., "desc": True}]
        """
        payload: Dict[str, Any] = {}
        if filter_:
            payload["filter"] = filter_
        if sort:
            payload["sort"] = sort
        if field_names:
            payload["field_names"] = field_names
        if view_id:
            payload["view_id"] = view_id
        body = (
            SearchAppTableRecordRequestBody(payload)
            if payload
            else (SearchAppTableRecordRequestBody.builder().build())
        )
        builder = (
            SearchAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(body)
            .page_size(page_size)
        )
        if page_token:
            builder = builder.page_token(page_token)
        request = builder.build()
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_record.search(request)
        return _unwrap(response, "search_records")

    @retry(max_attempts=3)
    def create_record(
        self, app_token: str, table_id: str, fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        """创建单条记录，返回 {"record": {...含 record_id}}"""
        request = (
            CreateAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(AppTableRecord({"fields": fields}))
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_record.create(request)
        return _unwrap(response, "create_record")

    @retry(max_attempts=3)
    def batch_create_records(
        self, app_token: str, table_id: str, records: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """批量创建记录（单次上限 1000 条）"""
        if not records:
            raise FeishuBitableApiError(-1, "records 不能为空", "batch_create_records")
        if len(records) > 1000:
            raise FeishuBitableApiError(
                -1, f"单次上限 1000 条，收到 {len(records)}", "batch_create_records"
            )
        body = BatchCreateAppTableRecordRequestBody(
            {"records": [{"fields": r} for r in records]}
        )
        request = (
            BatchCreateAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(body)
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_record.batch_create(request)
        return _unwrap(response, "batch_create_records")

    @retry(max_attempts=3)
    def update_record(
        self,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: Dict[str, Any],
    ) -> Dict[str, Any]:
        """更新单条记录（全量覆盖 fields）"""
        request = (
            UpdateAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .record_id(record_id)
            .request_body(AppTableRecord({"fields": fields}))
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_record.update(request)
        return _unwrap(response, "update_record")

    @retry(max_attempts=3)
    def delete_record(
        self, app_token: str, table_id: str, record_id: str
    ) -> Dict[str, Any]:
        """删除单条记录"""
        request = (
            DeleteAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .record_id(record_id)
            .build()
        )
        self._tm.rate_limiter.wait()
        with self._tm.lock:
            response = self._tm.client.bitable.v1.app_table_record.delete(request)
        return _unwrap(response, "delete_record")
