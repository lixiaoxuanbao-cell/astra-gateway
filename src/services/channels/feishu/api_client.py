"""
飞书 API 客户端 — Facade

组合 TokenManager / MessageApi / MediaApi，保持原有公共 API 不变。
所有现有 import 路径继续工作：
    from src.services.channels.feishu.api_client import FeishuApiClient

设计原则：
1. 线程安全：使用锁保护共享资源
2. 重试机制：自动重试临时性错误
3. 错误恢复：智能分类错误并执行恢复策略
4. 多机器人支持：支持不同凭证的客户端实例

使用示例：
    from src.services.channels.feishu.api_client import FeishuApiClient
    from src.config.channel_config import get_channel_config

    config = get_channel_config("feishu_ops")
    client = FeishuApiClient(
        app_id=config.app_id,
        app_secret=config.app_secret,
        chat_id=config.chat_id
    )
    client.send_text("Hello, Feishu!")
"""

import logging
from typing import Any, Dict, Optional

from src.core.channels import ChannelCode

from .media_api import MediaApi
from .message_api import MessageApi
from .token_manager import TokenManager

logger = logging.getLogger(__name__)

# 向后兼容：从子模块重新导出常量
from .message_api import (  # noqa: F401
    STATUS_COLOR_RULES,
    THEME_MAP,
    _auto_detect_color,
    _generate_dynamic_title,
)


class FeishuApiClient:
    """
    飞书 API 客户端（Facade）

    内部组合 TokenManager / MessageApi / MediaApi，
    对外保持与拆分前完全一致的方法签名。
    """

    channel_code = ChannelCode.FEISHU

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        chat_id: Optional[str] = None,
        timeout: int = 30,
        max_retries: int = 3,
    ):
        self._token_manager = TokenManager(
            app_id=app_id,
            app_secret=app_secret,
            chat_id=chat_id,
            timeout=timeout,
            max_retries=max_retries,
        )
        self._message_api = MessageApi(self._token_manager)
        self._media_api = MediaApi(self._token_manager)

        # 暴露底层 lark client 和 rate_limiter 以保持兼容
        self.client = self._token_manager.client
        self.rate_limiter = self._token_manager.rate_limiter

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------

    @property
    def chat_id(self) -> Optional[str]:
        return self._token_manager.chat_id

    # ------------------------------------------------------------------
    # 消息 API 委托
    # ------------------------------------------------------------------

    def send_text(
        self,
        text: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._message_api.send_text(
            text=text,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )

    def send_at_all(
        self,
        text: str,
        chat_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._message_api.send_at_all(text=text, chat_id=chat_id)

    def send_card(
        self,
        content: str,
        title: Optional[str] = None,
        status: str = "blue",
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._message_api.send_card(
            content=content,
            title=title,
            status=status,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )

    def reply_message(
        self,
        parent_id: str,
        content: str,
        msg_type: str = "text",
        at_user_ids: Optional[list] = None,
        title: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Optional[str]:
        return self._message_api.reply_message(
            parent_id=parent_id,
            content=content,
            msg_type=msg_type,
            at_user_ids=at_user_ids,
            title=title,
            status=status,
        )

    # ------------------------------------------------------------------
    # 媒体 API 委托
    # ------------------------------------------------------------------

    def send_image(
        self,
        image_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._media_api.send_image(
            image_path=image_path,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )

    def send_file(
        self,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._media_api.send_file(
            file_path=file_path,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )

    def send_audio(
        self,
        audio_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._media_api.send_audio(
            audio_path=audio_path,
            chat_id=chat_id,
            open_id=open_id,
        )

    def send_video(
        self,
        video_path: str,
        thumbnail_path: Optional[str] = None,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> Optional[str]:
        return self._media_api.send_video(
            video_path=video_path,
            thumbnail_path=thumbnail_path,
            chat_id=chat_id,
            open_id=open_id,
            duration_ms=duration_ms,
        )

    # ------------------------------------------------------------------
    # 基础设施委托
    # ------------------------------------------------------------------

    def health_check(self) -> bool:
        return self._token_manager.health_check()

    def get_status(self) -> Dict[str, Any]:
        return self._token_manager.get_status()
