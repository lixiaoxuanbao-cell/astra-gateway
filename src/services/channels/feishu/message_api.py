"""
飞书 API 客户端 — 消息 API

发送文本、卡片、回复等消息类操作。
依赖 TokenManager 提供的基础设施。
"""

import json
import logging
import re
from typing import Optional

from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
)

from .utils.markdown_adapter import build_card_elements
from .utils.retry import retry

logger = logging.getLogger(__name__)

# 卡片主题映射
THEME_MAP = {
    "blue": "primary",
    "red": "danger",
    "green": "success",
    "yellow": "warning",
    "grey": "neutral",
    "indigo": "indigo",
    "purple": "purple",
    "wathet": "wathet",
}

# 状态关键词 -> 颜色自动检测
STATUS_COLOR_RULES = [
    (("\U0001f6a8", "Error", "Failed", "\u274c", "FATAL", "错误", "失败"), "red"),
    (("\u2705", "Success", "完成", "成功", "Done"), "green"),
    (("\u26a0\ufe0f", "Warning", "注意", "警告"), "yellow"),
]


def _auto_detect_color(content: str, default: str = "blue") -> str:
    """根据内容关键词自动检测卡片颜色"""
    if default != "blue":
        return default
    for keywords, color in STATUS_COLOR_RULES:
        if any(kw in content for kw in keywords):
            return color
    return default


def _generate_dynamic_title(content: str, fallback: str = "Astra Notification") -> str:
    """从内容自动提取动态标题

    优先级：
    1. 用户显式指定的标题（非默认值）直接返回
    2. 正则提取身份/角色
    3. 状态指示符标题
    4. 首行摘要（截取前 30 字符）
    5. fallback 兜底
    """
    _DEFAULT_TITLES = ("Astra Notification", "AI Antigravity Notification")

    if fallback and fallback not in _DEFAULT_TITLES:
        return fallback

    match = re.search(r"(\*\*.*?\*\*):", content)
    if match:
        return match.group(1).replace("**", "")

    # 状态指示符
    if "\U0001f6a8" in content or "\u26a0\ufe0f" in content:
        return "\u26a0\ufe0f System Alert"
    if "\u2705" in content:
        return "\u2705 Operation Successful"

    for line in content.split("\n"):
        line = line.strip()
        if line and len(line) > 3:
            title = line[:30]
            if len(line) > 30:
                title += "..."
            return title

    return fallback


class MessageApi:
    """
    飞书消息发送 API

    通过组合持有 TokenManager 实例来访问基础设施。
    """

    def __init__(self, token_manager):
        self._tm = token_manager

    @retry(max_attempts=3)
    def send_text(
        self,
        text: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        """发送文本消息"""
        receive_id_type, receive_id = self._tm.resolve_receiver(chat_id, open_id)
        if not receive_id:
            logger.error("没有可用的 chat_id 或 open_id")
            return None

        self._tm.rate_limiter.wait()

        body_builder = (
            CreateMessageRequestBody.builder()
            .receive_id(receive_id)
            .msg_type("text")
            .content(json.dumps({"text": text}))
        )

        with self._tm.lock:
            request = (
                CreateMessageRequest.builder()
                .receive_id_type(receive_id_type)
                .request_body(body_builder.build())
                .build()
            )
            response = self._tm.client.im.v1.message.create(request)

        if not response.success():
            logger.error(f"发送文本失败: {response.code} - {response.msg}")
            return None

        platform_id = response.data.message_id
        logger.info(f"文本已发送 ({receive_id_type}): {platform_id}")
        return platform_id

    def send_at_all(
        self,
        text: str,
        chat_id: Optional[str] = None,
    ) -> Optional[str]:
        """向群组发送 @所有人 消息"""
        at_all_text = f'{text}<at user_id="all"></at>'
        return self.send_text(text=at_all_text, chat_id=chat_id)

    @retry(max_attempts=3)
    def send_card(
        self,
        content: str,
        title: Optional[str] = None,
        status: str = "blue",
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        """发送交互式卡片（动态标题 + 自动着色）"""
        receive_id_type, receive_id = self._tm.resolve_receiver(chat_id, open_id)
        if not receive_id:
            logger.error("没有可用的 chat_id 或 open_id")
            return None

        self._tm.rate_limiter.wait()

        final_title = _generate_dynamic_title(content, title)
        final_status = _auto_detect_color(content, status)
        template_color = THEME_MAP.get(final_status, "primary")

        processed_content = content.replace("\\n", "\n")
        content_elements = build_card_elements(processed_content)

        card_content = {
            "config": {
                "wide_screen_mode": True,
                "enable_forward": True,
            },
            "header": {
                "template": template_color,
                "title": {
                    "content": (
                        final_title
                        if re.match(
                            r"^[\U00010000-\U0010ffff\u2600-\u27bf\u2300-\u23ff\u2b50-\u2b55]",
                            final_title,
                        )
                        else f"✨ {final_title}"
                    ),
                    "tag": "plain_text",
                },
            },
            "elements": content_elements
            + [
                {"tag": "hr"},
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "plain_text",
                            "content": "Astra Gateway | Unified Service",
                        }
                    ],
                },
            ],
        }

        with self._tm.lock:
            if parent_id:
                pass  # 回复逻辑预留，当前走 create 接口

            request = (
                CreateMessageRequest.builder()
                .receive_id_type(receive_id_type)
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(receive_id)
                    .msg_type("interactive")
                    .content(json.dumps(card_content))
                    .build()
                )
                .build()
            )
            response = self._tm.client.im.v1.message.create(request)

        if not response.success():
            logger.error(f"发送卡片失败: {response.code} - {response.msg}")
            return None

        platform_id = response.data.message_id
        logger.info(f"卡片已发送 ({receive_id_type}): {platform_id}")
        return platform_id

    @retry(max_attempts=3)
    def reply_message(
        self,
        parent_id: str,
        content: str,
        msg_type: str = "text",
        at_user_ids: Optional[list] = None,
        title: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Optional[str]:
        """回复消息"""
        if not parent_id:
            logger.error("reply_message 需要 parent_id")
            return None

        self._tm.rate_limiter.wait()

        if msg_type == "text":
            if at_user_ids:
                at_prefix = "".join(
                    [f'<at user_id="{uid}"></at>' for uid in at_user_ids]
                )
                content = at_prefix + " " + content
            body_content = json.dumps({"text": content})
        elif msg_type == "interactive":
            body_content = self._build_card_body(content, title=title, status=status)
        else:
            logger.error(f"不支持的 msg_type: {msg_type}")
            return None

        from lark_oapi.api.im.v1 import (
            ReplyMessageRequest,
            ReplyMessageRequestBody,
        )

        with self._tm.lock:
            request = (
                ReplyMessageRequest.builder()
                .message_id(parent_id)
                .request_body(
                    ReplyMessageRequestBody.builder()
                    .msg_type(msg_type)
                    .content(body_content)
                    .build()
                )
                .build()
            )
            response = self._tm.client.im.v1.message.reply(request)

        if not response.success():
            logger.error(f"回复消息失败: {response.code} - {response.msg}")
            return None

        platform_id = response.data.message_id
        logger.info(f"消息已回复 (parent_id={parent_id}): {platform_id}")
        return platform_id

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _build_card_body(
        content: str,
        title: Optional[str] = None,
        status: Optional[str] = None,
    ) -> str:
        """构建卡片 JSON body（供 reply_message 复用）"""
        final_title = (
            _generate_dynamic_title(content, title)
            if title
            else _generate_dynamic_title(content)
        )
        final_status = status or _auto_detect_color(content)
        template_color = THEME_MAP.get(final_status, "primary")
        processed_content = content.replace("\\n", "\n")
        content_elements = build_card_elements(processed_content)

        header_title = final_title
        if not re.match(
            r"^[\U00010000-\U0010ffff\u2600-\u27bf\u2300-\u23ff\u2b50-\u2b55]",
            final_title,
        ):
            header_title = f"✨ {final_title}"

        card_content = {
            "config": {
                "wide_screen_mode": True,
                "enable_forward": True,
            },
            "header": {
                "template": template_color,
                "title": {
                    "content": header_title,
                    "tag": "plain_text",
                },
            },
            "elements": content_elements
            + [
                {"tag": "hr"},
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "plain_text",
                            "content": "Astra Gateway | Unified Service",
                        }
                    ],
                },
            ],
        }
        return json.dumps(card_content)
