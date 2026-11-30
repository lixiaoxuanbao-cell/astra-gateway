"""
WebSocket 消息解析与分发模块

负责：
- 飞书消息解析为 UnifiedMessage 统一格式
- WebSocket 事件 / 轮询数据两种格式的适配
- 合并转发消息处理
- 消息内容提取（text / post / image / file / interactive 等）
- 消息分发与 GatewaySession 自动维护
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List

import lark_oapi as lark
from lark_oapi.api.im.v1 import GetMessageRequest

from src.services.channels.base.channel_adapter import (
    UnifiedMessage,
)
from src.services.channels.feishu.attachment_parser import (
    parse_attachments,
)

logger = logging.getLogger(__name__)


class MessageHandlerMixin:
    """
    消息解析与分发 Mixin

    需要宿主类提供：
    - self.channel_code: ChannelCode
    - self.bot_configs: List[WsBotRuntime]
    - self.message_callback: Callable
    - self._lark_clients: Dict[str, Any]
    """

    def _get_or_create_lark_client(self, bot_name: str) -> Any:
        """
        获取或创建 Lark API Client（用于合并转发消息）

        参数：
            bot_name: Bot 名称

        返回：
            lark.Client 实例
        """
        if bot_name in self._lark_clients:
            return self._lark_clients[bot_name]

        bot_config = next((b for b in self.bot_configs if b.name == bot_name), None)
        if not bot_config:
            raise ValueError(f"Bot {bot_name} not found in bot_configs")

        client = (
            lark.Client.builder()
            .app_id(bot_config.app_id)
            .app_secret(bot_config.app_secret)
            .build()
        )

        self._lark_clients[bot_name] = client
        logger.debug(f"[{bot_name}] Lark API client created")
        return client

    def _dispatch_message(
        self,
        message: UnifiedMessage,
        bot_name: str,
    ) -> None:
        """
        分发消息到回调函数

        消息缓冲已移至 RPA 层（10秒窗口合并），
        此处直接传递给回调。
        """
        sender_type = message.raw_data.get("sender_type", "user")
        if sender_type != "app":
            try:
                from src.core.database import get_db_session
                from src.models.bot import Bot
                from src.services.chat_registration import (
                    ChatRegistrationService,
                )
                from src.services.session_store import SessionStore

                with get_db_session() as db:
                    bot = db.query(Bot).filter_by(bot_id=bot_name).first()
                    owner_consumer_id = bot.owner_consumer_id if bot else None

                    store = SessionStore(db)
                    chat_type = message.raw_data.get("chat_type")
                    if not chat_type:
                        logger.warning(
                            f"WebSocket: chat_type 缺失，降级为 p2p "
                            f"(keys: {list(message.raw_data.keys())})"
                        )
                        chat_type = "p2p"
                        message.raw_data["chat_type"] = chat_type
                    chat_id = message.raw_data.get("chat_id", "")
                    if chat_id:
                        if chat_type == "group":
                            ChatRegistrationService(db).auto_register_group(
                                bot_id=bot_name,
                                chat_id=chat_id,
                            )

                        session = store.create_or_update(
                            bot_id=bot_name,
                            chat_id=chat_id,
                            channel_code=message.channel_code,
                            chat_type=chat_type,
                            consumer_id=owner_consumer_id,
                        )
                        message.raw_data["session_id"] = session.session_id
                        db.commit()
                        logger.info(
                            f"WebSocket: created GatewaySession "
                            f"{session.session_id} with "
                            f"consumer_id={owner_consumer_id}"
                        )
            except Exception as e:
                logger.error(
                    f"WebSocket 自动维护 GatewaySession/群聊注册 失败: {e}",
                    exc_info=True,
                )

        if self.message_callback:
            self.message_callback(message)

    def parse_message(self, raw_data: Dict[str, Any]) -> UnifiedMessage:
        """
        解析飞书消息为统一格式

        参数：
            raw_data: 飞书原始消息数据

        返回：
            UnifiedMessage: 统一格式的消息对象

        抛出：
            ValueError: 消息格式无效
        """
        try:
            if "event" in raw_data:
                return self._parse_websocket_event(raw_data)

            if "message_id" in raw_data or "type" in raw_data:
                return self._parse_polling_message(raw_data)

            raise ValueError(f"Unknown message format: {list(raw_data.keys())}")

        except Exception as e:
            logger.error(f"Failed to parse message: {e}", exc_info=True)
            raise ValueError(f"Message parsing failed: {e}") from e

    def _parse_websocket_event(self, raw_data: Dict[str, Any]) -> UnifiedMessage:
        """解析 WebSocket 事件格式的消息"""
        event = raw_data.get("event", {})
        sender = event.get("sender", {})
        message = event.get("message", {})
        bot_name = raw_data.get("bot_name", "")

        message_id = message.get("message_id") or raw_data.get("message_id", "")
        chat_id = message.get("chat_id", "")
        create_time = message.get("create_time")

        mentions_in_event = message.get("mentions", [])
        if mentions_in_event:
            logger.info(f"[DEBUG] message.mentions found: {mentions_in_event}")
        else:
            logger.debug("[DEBUG] message.mentions is empty or missing")

        sender_id = _extract_sender_id(sender)

        if not message_id:
            raise ValueError("Missing message_id in event data")
        if not sender_id:
            raise ValueError("Missing sender_id in event data")

        content_dict = _parse_content_string(message.get("content", ""))
        msg_type = message.get("msg_type", "text")

        # 处理合并转发消息
        if msg_type == "merge_forward":
            return self._handle_merge_forward_inline(message_id, bot_name, raw_data)

        text, mentions = self._extract_text_from_content_safe(msg_type, content_dict)
        if not text:
            text = (
                f"[{msg_type}类型消息] (无法提取纯文本)\n"
                f"原始结构残留: "
                f"{json.dumps(content_dict, ensure_ascii=False)[:300]}"
            )

        attachments = parse_attachments(content_dict, msg_type, message_id, chat_id)

        mentions_list = message.get("mentions", [])
        if mentions_list:
            for mention in mentions_list:
                mentions.append(
                    {
                        "user_id": mention.get("id", ""),
                        "name": mention.get("name", ""),
                    }
                )
            logger.debug(
                f"[mentions] Extracted {len(mentions_list)} mentions "
                f"from message.mentions field"
            )

        if create_time:
            create_time_int = (
                int(create_time) if isinstance(create_time, str) else create_time
            )
            timestamp = datetime.fromtimestamp(create_time_int / 1000)
        else:
            timestamp = datetime.now()

        parent_id = message.get("parent_id")
        chat_type = message.get("chat_type")
        if not chat_type:
            logger.warning(
                f"_parse_websocket_event: chat_type 缺失，"
                f"message keys: {list(message.keys())}"
            )
        sender_name = (
            sender.get("sender_id", {}).get("user_id", "")
            if isinstance(sender.get("sender_id"), dict)
            else ""
        )

        raw_copy = {
            "chat_id": chat_id,
            "msg_type": msg_type,
            "sender_type": sender.get("sender_type", "user"),
            "root_id": message.get("root_id"),
            "parent_id": parent_id,
            "chat_type": chat_type,
            "sender_name": sender_name,
            "update_time": message.get("update_time"),
            "deleted": message.get("deleted", False),
        }

        if "bot_name" in raw_data:
            raw_copy["bot_name"] = raw_data["bot_name"]

        return UnifiedMessage(
            message_id=message_id,
            channel_code=self.channel_code.value,
            sender_id=sender_id,
            content=text,
            message_type=msg_type,
            timestamp=timestamp,
            attachments=attachments,
            mentions=mentions,
            raw_data=raw_copy,
        )

    def _parse_polling_message(self, raw_data: Dict[str, Any]) -> UnifiedMessage:
        """解析轮询获取的消息"""
        message_id = raw_data.get("message_id", "")
        msg_type = raw_data.get("type", "text")

        content_raw = raw_data.get("content") or raw_data.get("text", "")
        text, mentions = self._extract_text_from_content_safe(msg_type, content_raw)
        if not text:
            text = (
                f"[{msg_type}类型消息] (无法提取纯文本)\n"
                f"原始结构残留: {str(content_raw)[:300]}"
            )

        chat_id = raw_data.get("chat_id", "")
        bot_name = raw_data.get("bot_name", "")

        content_dict = {}
        if isinstance(content_raw, str):
            try:
                content_dict = json.loads(content_raw)
            except json.JSONDecodeError:
                content_dict = {}
        elif isinstance(content_raw, dict):
            content_dict = content_raw

        attachments = parse_attachments(content_dict, msg_type, message_id, chat_id)

        return UnifiedMessage(
            message_id=message_id,
            channel_code=self.channel_code.value,
            sender_id="polling",
            content=text,
            message_type=msg_type,
            timestamp=datetime.now(),
            attachments=attachments,
            mentions=mentions,
            raw_data={
                "chat_id": chat_id,
                "chat_type": raw_data.get("chat_type"),
                "polling": True,
                "bot_name": bot_name,
                "sender_type": raw_data.get("sender_type", "user"),
            },
        )

    def _handle_merge_forward_inline(
        self,
        message_id: str,
        bot_name: str,
        raw_data: Dict[str, Any],
    ) -> UnifiedMessage:
        """
        内联处理合并转发消息

        通过 Lark API 获取子消息并合并为单条 UnifiedMessage。
        """
        client = self._get_or_create_lark_client(bot_name)

        try:
            request = GetMessageRequest()
            request.message_id = message_id
            response = client.message.v1.message.get(request)

            if not response.code == 0 or not response.data:
                logger.warning(
                    f"[{bot_name}] Failed to get merge_forward "
                    f"content: {response.code}"
                )
                return UnifiedMessage(
                    message_id=message_id,
                    channel_code=self.channel_code.value,
                    sender_id=raw_data.get("event", {})
                    .get("sender", {})
                    .get("sender_id", ""),
                    content="[合并转发消息] (无法获取内容)",
                    message_type="merge_forward",
                    timestamp=datetime.now(),
                    mentions=[],
                    raw_data=raw_data,
                )

            merged_texts = []
            all_mentions = []

            for msg in response.data.forward_messages:
                text, mentions = self._extract_text_from_content_safe(
                    msg.msg_type, msg.content
                )
                sender_name = msg.sender.name if msg.sender else "Unknown"
                merged_texts.append(f"[{sender_name}] {text}")
                all_mentions.extend(mentions)

            sender_id = _extract_sender_id(raw_data.get("event", {}).get("sender", {}))

            return UnifiedMessage(
                message_id=message_id,
                channel_code=self.channel_code.value,
                sender_id=sender_id,
                content="\n".join(merged_texts),
                message_type="text",
                timestamp=datetime.now(),
                mentions=all_mentions,
                raw_data={
                    **raw_data,
                    "merge_forward": True,
                    "original_type": "merge_forward",
                },
            )

        except Exception as e:
            logger.error(
                f"[{bot_name}] Error handling merge_forward: {e}",
                exc_info=True,
            )
            return UnifiedMessage(
                message_id=message_id,
                channel_code=self.channel_code.value,
                sender_id=raw_data.get("event", {})
                .get("sender", {})
                .get("sender_id", ""),
                content=f"[合并转发消息处理失败: {str(e)}]",
                message_type="text",
                timestamp=datetime.now(),
                mentions=[],
                raw_data=raw_data,
            )

    def _extract_text_from_content_safe(
        self, msg_type: str, raw_content
    ) -> tuple[str, list]:
        """
        从消息内容中提取文本并解析 @mention 信息

        返回：
            tuple[str, list]: (纯文本内容, mentions列表)
        """
        if not raw_content:
            return "", []

        try:
            if isinstance(raw_content, str):
                c = json.loads(raw_content)
            else:
                c = raw_content

            if not isinstance(c, dict):
                return str(raw_content)[:100], []

            if msg_type == "text":
                return _extract_text_type(c)

            if msg_type == "post":
                return _extract_post_type(c)

            if msg_type == "image":
                return "[图片]", []

            if msg_type == "file":
                name = c.get("file_name", "")
                return f"[文件{name and ': ' + name or ''}]", []

            if msg_type == "audio":
                return "[音频]", []

            if msg_type == "media":
                return "[视频]", []

            if msg_type == "interactive":
                return _extract_interactive_type(c)

            return "", []

        except (json.JSONDecodeError, TypeError):
            return "", []


# ---------------------------------------------------------------------------
# Module-level helpers (stateless, no self)
# ---------------------------------------------------------------------------


def _extract_sender_id(sender: Dict[str, Any]) -> str:
    """从 sender 字典中提取 sender_id"""
    sender_id_raw = sender.get("sender_id", "")
    if hasattr(sender_id_raw, "open_id") and sender_id_raw.open_id:
        return sender_id_raw.open_id
    if isinstance(sender_id_raw, dict):
        return sender_id_raw.get("open_id") or sender_id_raw.get("user_id") or ""
    return str(sender_id_raw)


def _parse_content_string(content_str) -> dict:
    """将 content 字符串解析为 dict"""
    if not content_str:
        return {}
    if isinstance(content_str, str):
        try:
            return json.loads(content_str)
        except json.JSONDecodeError:
            return {}
    return content_str


def _extract_text_type(c: dict) -> tuple[str, list]:
    """提取 text 类型消息的文本和 mentions"""
    text = c.get("text", "")
    mention_pattern = r'<at user_id="([^"]+)">([^<]+)</at>'
    mentions = [
        {"user_id": uid, "name": name}
        for uid, name in re.findall(mention_pattern, text)
    ]
    cleaned_text = re.sub(mention_pattern, r"@\2", text)
    return cleaned_text, mentions


def _extract_post_type(c: dict) -> tuple[str, list]:
    """提取 post 类型消息的文本"""
    texts: List[str] = []
    for lang in ["zh_cn", "en_us", "ja_jp"]:
        if lang in c and isinstance(c[lang], dict):
            lang_data = c[lang]
            title = lang_data.get("title", "")
            if title:
                texts.append(f"【{title}】")
            for row in lang_data.get("content", []):
                if isinstance(row, list):
                    for el in row:
                        if isinstance(el, dict) and el.get("tag") == "text":
                            texts.append(el.get("text", ""))
            if texts:
                break
    return " ".join(texts), []


def _extract_interactive_type(c: dict) -> tuple[str, list]:
    """提取 interactive 类型消息的文本"""
    parts: List[str] = []
    header = c.get("header", {})
    title = header.get("title", {})
    if isinstance(title, dict):
        parts.append(title.get("content", ""))

    def _get_card_texts(elements):
        res = []
        for el in elements:
            if isinstance(el, list):
                res.extend(_get_card_texts(el))
                continue
            if not isinstance(el, dict):
                continue
            tag = el.get("tag", "")
            if tag in (
                "div",
                "markdown",
                "plain_text",
                "lark_md",
                "text",
            ):
                if "content" in el:
                    val = el.get("content", "").strip()
                    if val:
                        res.append(val)
                elif isinstance(el.get("text"), str):
                    val = el.get("text", "").strip()
                    if val:
                        res.append(val)
                elif isinstance(el.get("text"), dict):
                    val = el["text"].get("content", "").strip()
                    if val:
                        res.append(val)
            elif tag == "note":
                for sub in el.get("elements", []):
                    val = sub.get("content", "").strip()
                    if val:
                        res.append(val)
            elif tag in ("column_set", "column"):
                inner = el.get("columns", []) or el.get("elements", [])
                res.extend(_get_card_texts(inner))
            elif tag == "action":
                for action in el.get("actions", []):
                    act_txt = (action.get("text") or {}).get("content", "").strip()
                    if act_txt:
                        res.append(f"[按钮] {act_txt}")
        return res

    elements = c.get("elements", [])
    texts = _get_card_texts(elements)
    if texts:
        parts.extend(texts)

    return "\n".join(parts).strip(), []
