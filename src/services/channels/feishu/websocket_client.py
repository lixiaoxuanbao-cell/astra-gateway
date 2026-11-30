"""
飞书 WebSocket 客户端 (Facade)

继承 ChannelReceiver 抽象基类，实现飞书 WebSocket 消息接收。
实际逻辑拆分至三个子模块：
- ws_connection.py  -- 连接管理、重连逻辑、watchdog
- ws_message_handler.py -- 消息解析、回调分发
- ws_polling.py -- 轮询备份机制

本文件作为 facade，组合三个 Mixin 并保持公共 API 不变。
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.core.channels import ChannelCode
from src.services.channels.base.channel_adapter import (
    ChannelReceiver,
    UnifiedMessage,
)

# 子模块 Mixin
from src.services.channels.feishu.ws_connection import (
    ConnectionManagerMixin,
)
from src.services.channels.feishu.ws_message_handler import (
    MessageHandlerMixin,
)
from src.services.channels.feishu.ws_polling import PollingMixin

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WsBotRuntime:
    """
    Bot 运行时配置（不可变）

    属性：
        name: Bot 名称（如 "my_bot", "ops"）
        app_id: 飞书应用 ID
        app_secret: 飞书应用密钥
        chat_id: 监听的聊天 ID（为空则不参与轮询）
    """

    name: str
    app_id: str
    app_secret: str
    chat_id: str = ""


class FeishuWebSocketClient(
    ConnectionManagerMixin,
    MessageHandlerMixin,
    PollingMixin,
    ChannelReceiver,
):
    """
    飞书 WebSocket 客户端

    实现多 Bot 并行连接管理，每个 Bot 在独立线程中运行自己的 WebSocket。

    设计模式：
    - 适配器模式：继承 ChannelReceiver，适配飞书消息格式
    - 线程隔离：每个 Bot 独立线程 + 独立 event loop
    - 共享状态：所有 Bot 共享同一个消息处理器
    - Mixin 组合：连接管理 / 消息解析 / 轮询 三个关注点分离

    使用示例：
        client = FeishuWebSocketClient(
            bot_configs=runtimes,
            message_callback=handle_message
        )
        client.start()
    """

    # 渠道代码（类属性，必须设置）
    channel_code = ChannelCode.FEISHU  # 值为 1

    def __init__(
        self,
        bot_configs: List[WsBotRuntime],
        message_callback: Callable[[UnifiedMessage], None],
        polling_interval: int = 30,
        attachments_dir: Optional[str | Path] = None,
    ):
        """
        初始化 WebSocket 客户端

        参数：
            bot_configs: Bot 配置列表
            message_callback: 消息回调函数，接收 UnifiedMessage
            polling_interval: 轮询间隔（秒），默认 30
            attachments_dir: 附件存储根目录
        """
        self.bot_configs = bot_configs
        self.message_callback = message_callback
        self.polling_interval = polling_interval

        # 附件存储目录
        if attachments_dir is None:
            project_root = Path(__file__).parent.parent.parent.parent.parent
            attachments_dir = project_root / "data" / "attachments"
        self.attachments_dir = (
            Path(attachments_dir)
            if isinstance(attachments_dir, str)
            else attachments_dir
        )

        if not self.bot_configs:
            raise ValueError("No bot credentials provided to WebSocket client")

        # 连接状态：bot_name -> {"connected": bool, "last_event": float|None}
        self.connections: Dict[str, Dict[str, Any]] = {}
        self.is_running = False

        # WebSocket 线程列表
        self._ws_threads: List[threading.Thread] = []
        self._poll_thread: Optional[threading.Thread] = None

        # Lark API Client 缓存（用于合并转发消息处理）
        self._lark_clients: Dict[str, Any] = {}

        # 记录日志
        poll_bots = [b for b in self.bot_configs if b.chat_id]
        logger.info(
            f"FeishuWebSocketClient initialized: "
            f"{len(self.bot_configs)} bots, "
            f"{len(poll_bots)} with polling, "
            f"attachments_dir: {self.attachments_dir}"
        )
        polling_bot_names = {b.name: b.chat_id[:12] + "..." for b in poll_bots}
        logger.info(f"Polling bots: {polling_bot_names}")
