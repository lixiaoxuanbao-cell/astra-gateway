"""
飞书多维表格服务（业务层）

职责：
- 凭证解析（bot_id → 飞书应用凭证）与客户端组装
- 表格/字段/记录操作的透传与异常归一化
- 推送编排：把表格/记录摘要以卡片形式推送到飞书会话

传输细节见 channels/feishu/bitable_api.py（BitableApi）。
"""

import logging
import os
from typing import Any, Dict, List, Optional

from src.config.channel_config import get_channel_config
from src.services.channels.feishu.api_client import FeishuApiClient
from src.services.channels.feishu.bitable_api import (
    FIELD_TYPES,
    BitableApi,
    FeishuBitableApiError,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://feishu.cn"
MAX_CARD_FIELD_LINES = 20


class FeishuBitableError(Exception):
    """飞书多维表格业务错误（供 MCP 层转为工具错误返回）"""


class FeishuBitableService:
    """多维表格业务服务：CRUD 透传 + 卡片推送"""

    def __init__(self, bot_id: str = "astra") -> None:
        try:
            creds = get_channel_config().get_bot_credentials(bot_id, "feishu")
        except ValueError as exc:
            raise FeishuBitableError(f"凭证解析失败: {exc}") from exc

        self._bot_id = bot_id
        self._client = FeishuApiClient(app_id=creds.app_id, app_secret=creds.app_secret)
        # FeishuApiClient 组合了 TokenManager / MessageApi；BitableApi 复用同一基础设施
        self._api = BitableApi(self._client._token_manager)
        self._folder_token = os.getenv("FEISHU_BITABLE_FOLDER_TOKEN", "")
        self._base_url = os.getenv("FEISHU_BITABLE_BASE_URL", DEFAULT_BASE_URL).rstrip(
            "/"
        )

    # ------------------------------------------------------------------
    # 多维表格 App
    # ------------------------------------------------------------------

    def create_app(self, name: str) -> Dict[str, Any]:
        return self._call(
            "create_app", name=name, folder_token=self._folder_token or None
        )

    def get_app(self, app_token: str) -> Dict[str, Any]:
        return self._call("get_app", app_token=app_token)

    # ------------------------------------------------------------------
    # 数据表
    # ------------------------------------------------------------------

    def list_tables(
        self, app_token: str, page_token: Optional[str] = None
    ) -> Dict[str, Any]:
        return self._call("list_tables", app_token=app_token, page_token=page_token)

    def create_table(
        self,
        app_token: str,
        name: str,
        fields: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        self._validate_table_fields(fields)
        return self._call("create_table", app_token=app_token, name=name, fields=fields)

    def update_table(self, app_token: str, table_id: str, name: str) -> Dict[str, Any]:
        return self._call(
            "update_table", app_token=app_token, table_id=table_id, name=name
        )

    def delete_table(self, app_token: str, table_id: str) -> Dict[str, Any]:
        return self._call("delete_table", app_token=app_token, table_id=table_id)

    # ------------------------------------------------------------------
    # 字段
    # ------------------------------------------------------------------

    def list_fields(
        self, app_token: str, table_id: str, page_token: Optional[str] = None
    ) -> Dict[str, Any]:
        return self._call(
            "list_fields",
            app_token=app_token,
            table_id=table_id,
            page_token=page_token,
        )

    def create_field(
        self,
        app_token: str,
        table_id: str,
        field_name: str,
        field_type: int,
        property_: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if field_type not in FIELD_TYPES:
            raise FeishuBitableError(
                f"未知字段类型 {field_type}，可选: {dict(FIELD_TYPES.items())}"
            )
        return self._call(
            "create_field",
            app_token=app_token,
            table_id=table_id,
            field_name=field_name,
            field_type=field_type,
            property_=property_,
        )

    def update_field(
        self,
        app_token: str,
        table_id: str,
        field_id: str,
        field_name: Optional[str] = None,
        property_: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return self._call(
            "update_field",
            app_token=app_token,
            table_id=table_id,
            field_id=field_id,
            field_name=field_name,
            property_=property_,
        )

    def delete_field(
        self, app_token: str, table_id: str, field_id: str
    ) -> Dict[str, Any]:
        return self._call(
            "delete_field",
            app_token=app_token,
            table_id=table_id,
            field_id=field_id,
        )

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------

    def list_records(
        self,
        app_token: str,
        table_id: str,
        page_size: int = 100,
        page_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._call(
            "list_records",
            app_token=app_token,
            table_id=table_id,
            page_size=page_size,
            page_token=page_token,
        )

    def search_records(
        self,
        app_token: str,
        table_id: str,
        filter_: Optional[Dict[str, Any]] = None,
        sort: Optional[List[Dict[str, Any]]] = None,
        page_size: int = 100,
        page_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._call(
            "search_records",
            app_token=app_token,
            table_id=table_id,
            filter_=filter_,
            sort=sort,
            page_size=page_size,
            page_token=page_token,
        )

    def create_record(
        self, app_token: str, table_id: str, fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        self._validate_record_fields(fields)
        return self._call(
            "create_record", app_token=app_token, table_id=table_id, fields=fields
        )

    def batch_create_records(
        self, app_token: str, table_id: str, records: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        for i, rec in enumerate(records):
            self._validate_record_fields(rec, context=f"records[{i}]")
        return self._call(
            "batch_create_records",
            app_token=app_token,
            table_id=table_id,
            records=records,
        )

    def update_record(
        self,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: Dict[str, Any],
    ) -> Dict[str, Any]:
        self._validate_record_fields(fields)
        return self._call(
            "update_record",
            app_token=app_token,
            table_id=table_id,
            record_id=record_id,
            fields=fields,
        )

    def delete_record(
        self, app_token: str, table_id: str, record_id: str
    ) -> Dict[str, Any]:
        return self._call(
            "delete_record",
            app_token=app_token,
            table_id=table_id,
            record_id=record_id,
        )

    # ------------------------------------------------------------------
    # 推送
    # ------------------------------------------------------------------

    def build_record_url(
        self,
        app_token: str,
        table_id: str,
        record_id: Optional[str] = None,
    ) -> str:
        """构造多维表格深链（卡片内可点击跳转）"""
        url = f"{self._base_url}/base/{app_token}?table={table_id}"
        if record_id:
            url += f"&record={record_id}"
        return url

    def push_table_card(
        self,
        chat_id: str,
        app_token: str,
        table_id: str,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        """推送表格摘要卡片（表名 + 深链），返回 {"message_id"}"""
        tables = self._call("list_tables", app_token=app_token)
        table_name = next(
            (
                t.get("name")
                for t in tables.get("items", [])
                if t.get("table_id") == table_id
            ),
            table_id,
        )
        content = (
            f"**多维表格**: {title or table_name}\n"
            f"**数据表**: {table_name} (`{table_id}`)\n"
            f"[打开数据表]({self.build_record_url(app_token, table_id)})"
        )
        message_id = self._client.send_card(
            content=content, title=title or "多维表格通知", chat_id=chat_id
        )
        if not message_id:
            raise FeishuBitableError("表格卡片推送失败（未获得 message_id）")
        return {
            "message_id": message_id,
            "url": self.build_record_url(app_token, table_id),
        }

    def push_record_card(
        self,
        chat_id: str,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: Optional[Dict[str, Any]] = None,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        """推送记录内容卡片（字段键值对 + 深链），返回 {"message_id"}"""
        if fields is None:
            fields = self._fetch_record_fields(app_token, table_id, record_id)
        lines = [
            f"**{k}**: {_stringify(v)}"
            for k, v in list(fields.items())[:MAX_CARD_FIELD_LINES]
        ]
        if len(fields) > MAX_CARD_FIELD_LINES:
            lines.append(f"...（其余 {len(fields) - MAX_CARD_FIELD_LINES} 个字段省略）")
        content = "\n".join(lines) + (
            f"\n[打开记录]({self.build_record_url(app_token, table_id, record_id)})"
        )
        message_id = self._client.send_card(
            content=content, title=title or "多维表格记录", chat_id=chat_id
        )
        if not message_id:
            raise FeishuBitableError("记录卡片推送失败（未获得 message_id）")
        return {
            "message_id": message_id,
            "url": self.build_record_url(app_token, table_id, record_id),
        }

    def _fetch_record_fields(
        self, app_token: str, table_id: str, record_id: str
    ) -> Dict[str, Any]:
        """按 record_id 反查记录内容（推送未显式给 fields 时用）"""
        result = self._call(
            "search_records",
            app_token=app_token,
            table_id=table_id,
            filter_={
                "conjunction": "and",
                "conditions": [],
            },
        )
        for item in result.get("items", []):
            if item.get("record_id") == record_id:
                return item.get("fields", {})
        # search 条件为空时可能分页遗漏，退化为 list 首页查找
        listed = self._call("list_records", app_token=app_token, table_id=table_id)
        for item in listed.get("items", []):
            if item.get("record_id") == record_id:
                return item.get("fields", {})
        raise FeishuBitableError(f"记录 {record_id} 不存在于表 {table_id}")

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _call(self, method: str, **kwargs) -> Dict[str, Any]:
        """统一调用 BitableApi：剔除 None 参数，异常归一化为业务错误"""
        clean = {k: v for k, v in kwargs.items() if v is not None}
        try:
            return getattr(self._api, method)(**clean)
        except FeishuBitableApiError as exc:
            logger.error("bitable %s 失败: %s", method, exc)
            raise FeishuBitableError(str(exc)) from exc

    @staticmethod
    def _validate_table_fields(fields: Optional[List[Dict[str, Any]]]) -> None:
        if not fields:
            return
        for i, f in enumerate(fields):
            if not isinstance(f, dict) or not f.get("field_name") or "type" not in f:
                raise FeishuBitableError(
                    f"fields[{i}] 需包含 field_name 和 type，"
                    f"如 {{'field_name': '标题', 'type': 1}}"
                )

    @staticmethod
    def _validate_record_fields(
        fields: Dict[str, Any], context: str = "fields"
    ) -> None:
        if not isinstance(fields, dict) or not fields:
            raise FeishuBitableError(f"{context} 必须是非空 dict（字段名 → 值）")


def _stringify(value: Any) -> str:
    """卡片字段值友好化（list/dict 压缩为 JSON）"""
    if isinstance(value, (list, dict)):
        import json

        return json.dumps(value, ensure_ascii=False)[:200]
    return str(value) if value is not None else ""
