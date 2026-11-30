"""
WebSocket 轮询备份模块

负责：
- 定时轮询飞书 API 拉取最新消息（作为 WebSocket 的备份机制）
- 每个 Bot 独立维护已处理消息集合
- 支持纯图片/文件等多模态消息
"""

from __future__ import annotations

import json
import logging
import time
from typing import Dict

import lark_oapi as lark

from src.services.channels.feishu.attachment_parser import (
    ATTACHMENT_MSG_TYPES,
    has_attachment_keys,
)

logger = logging.getLogger(__name__)


class PollingMixin:
    """
    轮询备份 Mixin

    需要宿主类提供：
    - self.bot_configs: List[WsBotRuntime]
    - self.is_running: bool
    - self.polling_interval: int
    - self.parse_message(dict) -> UnifiedMessage
    - self._dispatch_message(UnifiedMessage, str) -> None
    """

    def _poll_messages(self) -> None:
        """
        轮询消息作为备份（每 N 秒）

        遍历所有有 chat_id 的 Bot，使用 API 拉取最新消息。
        每个 Bot 独立维护已处理消息集合，避免跨 Bot 消息 ID 冲突。
        """
        poll_bots = [bot for bot in self.bot_configs if bot.chat_id]
        if not poll_bots:
            logger.warning("No bots with chat_id configured, polling disabled")
            return

        processed_by_bot: Dict[str, set] = {bot.name: set() for bot in poll_bots}

        while self.is_running:
            try:
                time.sleep(self.polling_interval)

                for bot in poll_bots:
                    self._poll_single_bot(bot, processed_by_bot[bot.name])

                # 防止 processed_msgs 无限增长
                for bot_name, msgs in processed_by_bot.items():
                    if len(msgs) > 2000:
                        processed_by_bot[bot_name] = set(list(msgs)[-1000:])

            except Exception as e:
                logger.error(f"Polling loop error: {e}")

    def _poll_single_bot(
        self,
        bot,
        processed_msgs: set,
    ) -> None:
        """
        轮询单个 Bot 的消息

        参数：
            bot: WsBotRuntime 配置
            processed_msgs: 已处理消息 ID 集合
        """
        try:
            client = (
                lark.Client.builder()
                .app_id(bot.app_id)
                .app_secret(bot.app_secret)
                .build()
            )

            request = (
                lark.im.v1.ListMessageRequest.builder()
                .container_id_type("chat")
                .container_id(bot.chat_id)
                .page_size(20)
                .build()
            )

            resp = client.im.v1.message.list(request)

            if not resp.success():
                logger.warning(
                    f"[POLLING][{bot.name}] API failed: " f"{resp.code} {resp.msg}"
                )
                return

            items = resp.data.items or []
            new_count = 0

            for item in items:
                msg_id = item.message_id
                if msg_id in processed_msgs:
                    continue

                content_dict = (
                    json.loads(item.body.content) if item.body.content else {}
                )

                msg_type = getattr(item, "msg_type", "text")
                text = content_dict.get("text", "").strip()

                has_text = bool(text)
                has_attachments = (
                    msg_type in ATTACHMENT_MSG_TYPES
                    or has_attachment_keys(content_dict)
                )

                if not has_text and not has_attachments:
                    continue

                logger.info(
                    f"[POLLING][{bot.name}] New message: "
                    f"type={msg_type}, "
                    f"text={text[:30] if text else '(纯附件)'}"
                )

                message_data = {
                    "message_id": msg_id,
                    "chat_id": bot.chat_id,
                    "chat_type": getattr(item, "chat_type", None) or "p2p",
                    "type": msg_type,
                    "text": text,
                    "bot_name": bot.name,
                    "sender_type": (
                        getattr(item.sender, "sender_type", "user")
                        if hasattr(item, "sender")
                        else "user"
                    ),
                    "content": content_dict,
                }

                try:
                    unified_msg = self.parse_message(message_data)
                    self._dispatch_message(unified_msg, bot.name)
                    processed_msgs.add(msg_id)
                    new_count += 1
                except Exception as e:
                    logger.error(
                        f"[POLLING][{bot.name}] " f"Failed to parse message: {e}"
                    )

            if new_count > 0:
                logger.info(
                    f"[POLLING][{bot.name}] " f"Polled {new_count} new messages"
                )

        except Exception as e:
            logger.error(f"[POLLING][{bot.name}] Error: {e}")
