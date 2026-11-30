"""
WebSocket 连接管理模块

负责：
- 多 Bot 并行 WebSocket 连接管理
- 线程本地 asyncio loop 隔离
- 指数退避重连
- 健康检查 watchdog
- 断线通知
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import lark_oapi as lark
import nest_asyncio
from lark_oapi.ws import Client as WSClient

from src.services.channels.base.channel_adapter import (
    UnifiedMessage,
)

logger = logging.getLogger(__name__)


def _notify_disconnect(bot_name: str, reason: str) -> None:
    """WebSocket 断线时发送飞书通知（异步，不阻塞重连）"""
    try:
        api_key = os.environ.get("MCP_CLIENT_API_KEY", "")
        api_secret = os.environ.get("MCP_CLIENT_API_SECRET", "")

        if not api_key or not api_secret:
            logger.warning(
                f"[{bot_name}] 断线通知跳过: MCP_CLIENT_API_KEY/SECRET 未配置"
            )
            return

        # 从数据库查询系统默认 Bot，替代环境变量硬编码
        default_bot = ""
        try:
            from src.core.database import get_db_session
            from src.services.bot_service import BotService

            db = get_db_session()
            try:
                svc = BotService(db)
                bot = svc.get_system_default_bot()
                if bot:
                    default_bot = bot.bot_id
            finally:
                db.close()
        except Exception:
            pass

        # 转义 reason 中的特殊字符，防止注入
        safe_reason = reason.replace("'", "").replace('"', "").replace("\\", "")[:100]

        subprocess.Popen(
            [
                "python3",
                "-c",
                "import sys; sys.path.insert(0, '.');"
                "from src.gateway.mcp_server import send_message;"
                f"send_message("
                f"  api_key='{api_key}',"
                f"  api_secret='{api_secret}',"
                f"  bot_id='{default_bot}',"
                f"  message_type='card',"
                f'  content=\'{{"title": "WebSocket 断线告警", "content": '
                f'"Bot: {bot_name}\\n原因: {safe_reason}\\n正在自动重连..."}}\','
                f")",
            ],
            cwd=str(Path(__file__).parent.parent.parent.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        logger.warning(f"[{bot_name}] 断线通知发送失败: {e}")


class _ThreadLocalLoop:
    """
    代理对象，将所有属性访问委托给线程本地的 asyncio loop。

    用于解决 lark_oapi 库内部使用模块级 loop 变量导致的多线程冲突问题。
    每个线程设置自己的 loop，通过代理透明访问。
    """

    def __init__(self):
        self._local = threading.local()

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """设置当前线程的 event loop"""
        self._local.loop = loop

    def __getattr__(self, name: str) -> Any:
        """代理所有属性访问到线程本地 loop"""
        return getattr(self._local.loop, name)


# 全局代理实例（被 lark_oapi 内部使用）
_loop_proxy = _ThreadLocalLoop()


class ConnectionManagerMixin:
    """
    WebSocket 连接管理 Mixin

    提供多 Bot 并行连接、指数退避重连、watchdog 健康检查。
    需要宿主类提供：
    - self.bot_configs: List[WsBotRuntime]
    - self.is_running: bool
    - self.connections: Dict[str, Dict[str, Any]]
    - self.message_callback: Callable
    - self.polling_interval: int
    - self.parse_message(dict) -> UnifiedMessage
    - self._dispatch_message(UnifiedMessage, str) -> None
    - self._poll_messages() -> None
    """

    def start(self) -> None:
        """
        启动接收服务

        为每个 Bot 启动独立的 WebSocket 线程，并启动轮询备份线程。
        """
        if self.is_running:
            logger.warning("WebSocket client is already running")
            return

        self.is_running = True

        # 启动每个 Bot 的 WebSocket 线程
        for bot in self.bot_configs:
            ws_thread = threading.Thread(
                target=self._run_ws_for_bot,
                args=(bot,),
                daemon=True,
                name=f"ws-feishu-{bot.name}",
            )
            ws_thread.start()
            self._ws_threads.append(ws_thread)
            logger.info(f"[{bot.name}] WebSocket thread started")
            time.sleep(1)  # 错开连接避免并发冲突

        # 启动轮询备份线程
        self._poll_thread = threading.Thread(
            target=self._poll_messages,
            daemon=True,
            name="poll-feishu",
        )
        self._poll_thread.start()

        # 启动健康检查 watchdog 线程
        self._watchdog_thread = threading.Thread(
            target=self._run_watchdog,
            daemon=True,
            name="ws-watchdog",
        )
        self._watchdog_thread.start()

        logger.info(
            f"All {len(self.bot_configs)} bot threads started, "
            f"polling interval: {self.polling_interval}s, watchdog enabled"
        )

    def stop(self) -> None:
        """
        停止接收服务

        设置停止标志，线程会在下次循环检查时退出。
        """
        self.is_running = False
        logger.info("WebSocket client stop requested, threads will exit on next check")

    def _run_ws_for_bot(self, bot) -> None:
        """
        为单个 Bot 运行 WebSocket 连接（独立线程 + 独立事件循环）

        参数：
            bot: WsBotRuntime 配置
        """
        new_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(new_loop)
        nest_asyncio.apply(new_loop)

        # 将线程本地 loop 注入代理，lark_oapi 内部透明使用
        _loop_proxy.set_loop(new_loop)
        from lark_oapi.ws import client as lark_ws_mod

        lark_ws_mod.loop = _loop_proxy

        logger.info(f"[{bot.name}] Connecting with APP_ID: {bot.app_id[:8]}...")

        _BASE_DELAY = 5
        _MAX_DELAY = 300  # 5 分钟上限
        retry_delay = _BASE_DELAY

        while self.is_running:
            try:
                # 创建消息处理器
                def make_handler(bot_name: str):
                    def handler(data: lark.im.v1.P2ImMessageReceiveV1):
                        event_dict = {
                            "event": {
                                "sender": (
                                    {
                                        "sender_id": getattr(
                                            data.event.sender, "sender_id", None
                                        ),
                                        "sender_type": getattr(
                                            data.event.sender, "sender_type", "user"
                                        ),
                                    }
                                    if data.event and data.event.sender
                                    else {}
                                ),
                                "message": (
                                    {
                                        "message_id": getattr(
                                            data.event.message, "message_id", None
                                        ),
                                        "chat_id": getattr(
                                            data.event.message, "chat_id", None
                                        ),
                                        "chat_type": getattr(
                                            data.event.message, "chat_type", None
                                        ),
                                        "msg_type": getattr(
                                            data.event.message, "message_type", "text"
                                        ),
                                        "content": getattr(
                                            data.event.message, "content", "{}"
                                        ),
                                        "create_time": getattr(
                                            data.event.message, "create_time", None
                                        ),
                                        "update_time": getattr(
                                            data.event.message, "update_time", None
                                        ),
                                        "root_id": getattr(
                                            data.event.message, "root_id", None
                                        ),
                                        "parent_id": getattr(
                                            data.event.message, "parent_id", None
                                        ),
                                    }
                                    if data.event and data.event.message
                                    else {}
                                ),
                            },
                            "bot_name": bot_name,
                        }

                        try:
                            unified_msg = self.parse_message(event_dict)
                            self._dispatch_message(unified_msg, bot_name)
                            self.connections[bot_name]["last_event"] = time.time()
                        except Exception as e:
                            logger.error(f"[{bot_name}] Failed to handle message: {e}")

                    return handler

                event_handler = (
                    lark.EventDispatcherHandler.builder("", "")
                    .register_p2_im_message_receive_v1(make_handler(bot.name))
                    .build()
                )

                client = WSClient(
                    bot.app_id,
                    bot.app_secret,
                    event_handler=event_handler,
                    log_level=lark.LogLevel.INFO,
                )

                self.connections[bot.name] = {
                    "connected": True,
                    "last_event": None,
                }
                logger.info(f"[{bot.name}] WebSocket client starting...")
                client.start()

                # 连接结束后更新状态
                self.connections[bot.name] = {
                    "connected": False,
                    "last_event": None,
                }
                logger.warning(
                    f"[{bot.name}] WebSocket 连接断开，{retry_delay}s 后重连"
                )
                _notify_disconnect(bot.name, "连接正常断开")
                time.sleep(min(retry_delay, _BASE_DELAY * 2))
                retry_delay = _BASE_DELAY

            except Exception as e:
                self.connections[bot.name] = {
                    "connected": False,
                    "last_event": None,
                }
                logger.error(f"[{bot.name}] WebSocket error: {e}", exc_info=True)
                _notify_disconnect(bot.name, str(e)[:100])
                jitter = random.uniform(0, retry_delay * 0.3)
                sleep_time = retry_delay + jitter
                logger.info(
                    f"[{bot.name}] 等待 {sleep_time:.1f}s 后重试 "
                    f"(base={retry_delay}s)"
                )
                time.sleep(sleep_time)
                retry_delay = min(retry_delay * 2, _MAX_DELAY)

    def _run_watchdog(self) -> None:
        """
        健康检查 watchdog -- 每 60 秒检测连接状态，
        全部断连超过 2 分钟发飞书告警。
        """
        _CHECK_INTERVAL = 60
        _ALERT_THRESHOLD = 120  # 2 分钟
        _all_down_since: Optional[float] = None
        _alerted = False

        while self.is_running:
            time.sleep(_CHECK_INTERVAL)

            try:
                connected = [
                    name
                    for name, c in self.connections.items()
                    if c.get("connected", False)
                ]

                if connected:
                    if _all_down_since is not None:
                        logger.info(f"[WATCHDOG] 连接恢复: {connected}")
                    _all_down_since = None
                    _alerted = False
                else:
                    now = time.time()
                    if _all_down_since is None:
                        _all_down_since = now
                        logger.warning("[WATCHDOG] 所有 WebSocket 连接已断开")

                    down_duration = now - _all_down_since
                    if down_duration >= _ALERT_THRESHOLD and not _alerted:
                        bot_names = ", ".join(self.connections.keys())
                        logger.error(
                            f"[WATCHDOG] 全部断连超过 {int(down_duration)}s，"
                            f"发送告警"
                        )
                        _notify_disconnect(
                            "ALL",
                            f"所有 Bot ({bot_names}) 断连超过 "
                            f"{int(down_duration)}s",
                        )
                        _alerted = True

            except Exception as e:
                logger.error(f"[WATCHDOG] 检查异常: {e}")

    def health_check(self) -> bool:
        """
        健康检查

        返回：
            bool: 至少一个连接活跃返回 True
        """
        return any(c.get("connected", False) for c in self.connections.values())

    def get_health_status(self) -> Dict[str, Any]:
        """获取详细健康状态"""
        connected_bots = [
            name for name, c in self.connections.items() if c.get("connected", False)
        ]

        return {
            "healthy": self.health_check(),
            "status": "running" if self.is_running else "stopped",
            "channel_code": self.channel_code.value,
            "channel_name": self.channel_code.get_channel_name(self.channel_code.value),
            "total_bots": len(self.bot_configs),
            "connected_bots": connected_bots,
            "connections": self.connections,
            "polling_enabled": any(b.chat_id for b in self.bot_configs),
        }

    @property
    def is_connected(self) -> bool:
        """快捷访问：是否有任何连接活跃"""
        return self.health_check()

    @property
    def connected_bots(self) -> List[str]:
        """快捷访问：已连接的 Bot 名称列表"""
        return [
            name for name, c in self.connections.items() if c.get("connected", False)
        ]

    def extract_session_id(self, message: UnifiedMessage) -> str:
        """
        提取飞书 SessionID

        规则: feishu_{chat_id}
        """
        chat_id = message.raw_data.get("chat_id", "")
        if chat_id:
            return f"feishu_{chat_id}"
        return f"feishu_{message.sender_id}"
