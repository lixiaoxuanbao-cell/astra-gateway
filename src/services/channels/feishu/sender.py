"""
飞书消息发送器

实现 ChannelSender 接口，支持多 Bot 路由。

设计原则：
1. 实现 ChannelSender 抽象接口
2. 支持多机器人路由
3. 统一的错误处理和日志记录
4. 线程安全

使用示例：
    from src.services.channels.feishu.sender import FeishuSender
    from src.services.channels.base.channel_sender import SendMessage

    sender = FeishuSender(bot_name="ops")
    result = sender.send(SendMessage.text_message("Hello"))
"""

import logging
from pathlib import Path
from typing import Optional

from src.core.channels import ChannelCode
from src.services.channels.base.channel_sender import (
    ChannelSender,
    ChannelStatus,
    MessageType,
    SendMessage,
    SendResult,
    SendStatus,
)

from .api_client import FeishuApiClient

logger = logging.getLogger(__name__)


class FeishuSender(ChannelSender):
    """
    飞书消息发送器

    实现 ChannelSender 接口，提供统一的消息发送能力。
    """

    # 渠道代码
    channel_code = ChannelCode.FEISHU

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        chat_id: Optional[str] = None,
        timeout: int = 30,
        max_retries: int = 3,
    ):
        """
        参数：
            app_id: 飞书应用 ID
            app_secret: 飞书应用密钥
            chat_id: 默认聊天 ID
            timeout: 请求超时时间（秒）
            max_retries: 最大重试次数
        """
        self._app_id = app_id
        self._app_secret = app_secret
        self._chat_id = chat_id
        self._timeout = timeout
        self._max_retries = max_retries

        # 创建 API 客户端
        self._client = FeishuApiClient(
            app_id=app_id,
            app_secret=app_secret,
            chat_id=chat_id,
            timeout=timeout,
            max_retries=max_retries,
        )

        # 统计信息
        self._stats = {
            "success_count": 0,
            "failure_count": 0,
            "total_count": 0,
        }

        logger.info(f"飞书发送器已初始化 (chat_id: {chat_id or 'not set'})")

    def _resolve_receiver(
        self, message: SendMessage
    ) -> tuple[Optional[str], Optional[str], Optional[SendResult]]:
        """解析接收者，空时返回 skipped 结果（不再冒充 sent）"""
        receiver_type, receiver_id = message.get_receiver()
        if not receiver_id:
            # 3C: 彻底移除降级到原生 default chat_id 的逻辑，阻止信息串台
            # 2026-08-24 故障教训：曾以 success+sent 记录，导致回复静默丢失且监控失真。
            # 现返回 SKIPPED 状态：DB 如实记录，便于告警与排查。
            logger.error(
                "FeishuSender: 没有可用的 target (chat_id/open_id)，消息未投递"
                "（status=skipped）。上游排查方向：调用方是否漏带 chat_id / "
                "路由上下文是否注入（RPA 合并器/路由块）。content 前缀: %s",
                str(message.content)[:80],
            )
            return (
                None,
                None,
                SendResult(
                    success=True,  # 不触发调用方重试风暴；投递事实由 status 表达
                    status=SendStatus.SKIPPED,
                    message_id="msg_silent_skip",
                    platform_message_id="silent_skip_no_target",
                    error_message="no_target: 消息未投递（缺少 chat_id/open_id）",
                ),
            )
        return receiver_type, receiver_id, None

    def send(self, message: SendMessage) -> SendResult:
        """
        发送消息（核心方法）

        参数：
            message: 要发送的消息

        返回：
            SendResult: 发送结果
        """
        self._stats["total_count"] += 1

        try:
            # 解析接收者
            receiver_type, receiver_id, early_result = self._resolve_receiver(message)
            if early_result:
                self._stats["success_count"] += 1
                return early_result

            # 根据消息类型调用对应的方法
            platform_id = None
            if message.message_type == MessageType.TEXT:
                if message.options.get("at_all"):
                    platform_id = self._client.send_at_all(
                        text=message.content, chat_id=message.chat_id
                    )
                elif message.parent_id:
                    platform_id = self._client.reply_message(
                        parent_id=message.parent_id,
                        content=message.content,
                        msg_type="text",
                        at_user_ids=message.options.get("at_user_ids"),
                    )
                else:
                    platform_id = self._client.send_text(
                        text=message.content,
                        parent_id=message.parent_id,
                        **{receiver_type: receiver_id},
                    )
            elif message.message_type == MessageType.CARD:
                if message.parent_id:
                    platform_id = self._client.reply_message(
                        parent_id=message.parent_id,
                        content=message.content,
                        msg_type="interactive",
                        at_user_ids=message.options.get("at_user_ids"),
                        title=message.title,
                        status=message.options.get("status", "blue"),
                    )
                else:
                    platform_id = self._client.send_card(
                        content=message.content,
                        title=message.title,
                        status=message.options.get("status", "blue"),
                        parent_id=message.parent_id,
                        **{receiver_type: receiver_id},
                    )
            elif message.message_type == MessageType.IMAGE:
                if not message.file_path:
                    return SendResult.failure_result("图片消息必须提供 file_path")
                platform_id = self._client.send_image(
                    image_path=message.file_path,
                    parent_id=message.parent_id,
                    **{receiver_type: receiver_id},
                )
            # ... 其他类型同理，目前主要支持 TEXT, CARD, IMAGE 的 ID 回填
            elif message.message_type == MessageType.FILE:
                if not message.file_path:
                    return SendResult.failure_result("文件消息必须提供 file_path")
                platform_id = self._client.send_file(
                    file_path=message.file_path, **{receiver_type: receiver_id}
                )
            elif message.message_type == MessageType.AUDIO:
                if not message.file_path:
                    return SendResult.failure_result("音频消息必须提供 file_path")
                platform_id = self._client.send_audio(
                    audio_path=message.file_path, **{receiver_type: receiver_id}
                )
            elif message.message_type == MessageType.VIDEO:
                if not message.file_path:
                    return SendResult.failure_result("视频消息必须提供 file_path")
                platform_id = self._client.send_video(
                    video_path=message.file_path,
                    thumbnail_path=message.options.get("thumbnail_path"),
                    duration_ms=message.options.get("duration_ms"),
                    **{receiver_type: receiver_id},
                )
            elif message.message_type == MessageType.MARKDOWN:
                # Markdown 转为文档发布
                from .document_publisher import DocumentPublisher

                publisher = DocumentPublisher(
                    app_id=self._app_id, app_secret=self._app_secret
                )
                doc_url = publisher.publish_markdown(
                    title=message.title or "Markdown 文档", content=message.content
                )
                if doc_url:
                    # 发送文档链接
                    platform_id = self._client.send_text(
                        text=f"📄 {message.title or '文档'}\n\n{doc_url}",
                        **{receiver_type: receiver_id},
                    )
                else:
                    platform_id = None
            else:
                return SendResult.failure_result(
                    f"不支持的消息类型: {message.message_type.value}"
                )

            if platform_id:
                self._stats["success_count"] += 1
                return SendResult.success_result(
                    message_id=f"feishu_{self._stats['total_count']}",
                    platform_message_id=platform_id,
                )
            else:
                self._stats["failure_count"] += 1
                return SendResult.failure_result("发送失败或未获取到消息 ID")

        except Exception as e:
            self._stats["failure_count"] += 1
            self.handle_send_error(e, message)
            return SendResult.failure_result(str(e))

    def send_text(
        self,
        content: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> SendResult:
        """发送文本消息"""
        message = SendMessage.text_message(
            content, chat_id, open_id, parent_id=parent_id
        )
        return self.send(message)

    def send_card(
        self,
        content: str,
        title: Optional[str] = None,
        status: str = "blue",
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> SendResult:
        """发送卡片消息"""
        message = SendMessage.card_message(
            content, title, status, chat_id, open_id, parent_id=parent_id
        )
        return self.send(message)

    def send_image(
        self,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> SendResult:
        """发送图片消息"""
        message = SendMessage.image_message(
            file_path, chat_id, open_id, parent_id=parent_id
        )
        return self.send(message)

    def send_file(
        self,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> SendResult:
        """发送文件消息"""
        message = SendMessage.file_message(file_path, chat_id, open_id)
        return self.send(message)

    def send_markdown_doc(
        self,
        md_file_path: str,
        title: Optional[str] = None,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> Optional[str]:
        """
        发送 Markdown 文档

        将 Markdown 文件转换为飞书文档并发送链接。

        参数：
            md_file_path: Markdown 文件路径
            title: 文档标题（可选，默认使用文件名）
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            Optional[str]: 文档 URL，失败返回 None
        """
        md_path = Path(md_file_path)
        if not md_path.exists():
            logger.error(f"Markdown 文件不存在: {md_file_path}")
            return None

        with open(md_path, "r", encoding="utf-8") as f:
            content = f.read()

        if not title:
            title = md_path.stem

        logger.info(f"正在转换 Markdown 文档: {title}")

        from .document_publisher import DocumentPublisher

        publisher = DocumentPublisher(app_id=self._app_id, app_secret=self._app_secret)
        doc_url = publisher.publish_markdown(title=title, content=content)

        if doc_url:
            # 发送文档链接
            receiver_type, receiver_id = self._get_receiver(chat_id, open_id)
            if receiver_id:
                self._client.send_text(
                    text=f"📄 {title}\n\n文档链接：{doc_url}",
                    **{receiver_type: receiver_id},
                )
            logger.info(f"✅ 文档已转换并发送: {doc_url}")
            return doc_url
        else:
            logger.error("文档转换失败")
            return None

    def _get_receiver(
        self, chat_id: Optional[str] = None, open_id: Optional[str] = None
    ) -> tuple:
        """获取接收者信息"""
        if chat_id:
            return "chat_id", chat_id
        if open_id:
            return "open_id", open_id
        if self._chat_id:
            return "chat_id", self._chat_id
        return None, None

    def get_status(self) -> ChannelStatus:
        """获取渠道状态"""
        client_status = self._client.get_status()
        return ChannelStatus(
            available=True,
            healthy=client_status["healthy"],
            statistics=self._stats.copy(),
        )

    def health_check(self) -> bool:
        """健康检查"""
        return self._client.health_check()

    def get_supported_message_types(self) -> list:
        """获取支持的消息类型"""
        return [
            MessageType.TEXT.value,
            MessageType.CARD.value,
            MessageType.IMAGE.value,
            MessageType.FILE.value,
            MessageType.AUDIO.value,
            MessageType.VIDEO.value,
            MessageType.MARKDOWN.value,
        ]
