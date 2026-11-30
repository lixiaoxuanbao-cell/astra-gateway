"""
发送服务入口模块

统一管理发送服务，根据 bot_id 路由到对应渠道。

设计原则：
1. 单例模式 + 线程安全
2. 根据 bot_id 路由到对应渠道
3. 统一的错误处理和日志记录
4. 支持动态注册发送器

使用示例：
    from src.services.sender_service import get_sender_service

    service = get_sender_service()
    result = service.send_text("bot_id", "Hello")
"""

import threading
from typing import Any, Dict, Optional

from src.core.logging_config import get_logger
from src.services.channels.base.channel_sender import (
    ChannelSender,
    SendMessage,
    SendResult,
)

logger = get_logger(__name__)


class SenderService:
    """
    发送服务（单例模式 + 线程安全）

    管理所有渠道的发送器，提供统一的消息发送接口。
    """

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return

        self._senders: Dict[str, ChannelSender] = {}
        self._channel_senders: Dict[int, ChannelSender] = {}
        self._lock = threading.RLock()
        self._initialized = True

        logger.info("发送服务已初始化")

    def initialize(self) -> None:
        """统一初始化入口：先尝试 DB，失败或无数据时 fallback 到配置文件"""
        db_count = self._initialize_from_db()
        if db_count > 0:
            logger.info(f"初始化完成: {db_count} 个 bot 从 DB 加载")
            return

        logger.info("DB 无可用 bot，fallback 到配置文件")
        config_count = self._initialize_from_config()
        logger.info(f"初始化完成: {config_count} 个 bot 从 config fallback 加载")

    def _initialize_from_db(self) -> int:
        """从数据库加载所有活跃 bot 发送器，返回成功注册数量"""
        from src.services.channels.feishu.sender import FeishuSender

        try:
            from src.core.database import get_db_session
            from src.models.bot import Bot

            with get_db_session() as db:
                active_bots = db.query(Bot).filter(Bot.status == "active").all()
        except Exception as e:
            logger.error(f"从数据库查询活跃 bot 异常: {e}")
            return 0

        count = 0
        for bot in active_bots:
            if bot.channel_name != "feishu":
                continue
            try:
                app_id = bot.app_id
                app_secret = bot.get_app_secret()
                chat_id = bot.default_chat_id
                if not app_id or not app_secret:
                    logger.warning(f"机器人 {bot.bot_id} 凭证不足，跳过注册")
                    continue
                sender = FeishuSender(
                    app_id=app_id,
                    app_secret=app_secret,
                    chat_id=chat_id or "",
                )
                self.register_sender(bot.bot_id, sender)
                logger.info(f"bot {bot.bot_id} loaded from DB")
                count += 1
            except Exception as e:
                logger.error(f"初始化机器人 {bot.bot_id} 失败: {e}")
        return count

    def _initialize_from_config(self) -> int:
        """从配置文件加载 bot 发送器，返回成功注册数量"""
        import json
        import os
        from pathlib import Path

        import dotenv

        from src.services.channels.feishu.sender import FeishuSender

        project_root = Path(__file__).parent.parent.parent
        bot_config_path = project_root / "configs" / "bot_config.json"
        env_path = project_root / ".env"

        if not bot_config_path.exists():
            logger.warning(f"跳过初始化：配置文件不存在 {bot_config_path}")
            return 0

        if env_path.exists():
            dotenv.load_dotenv(env_path, override=False)

        with open(bot_config_path) as f:
            config = json.load(f)

        count = 0
        for bot_id, bot_cfg in config.get("bots", {}).items():
            try:
                env_suffix = bot_cfg.get("env_suffix", "")
                env_key = f"_{env_suffix}" if env_suffix else ""
                app_id = os.getenv(f"FEISHU_APP_ID{env_key}") or bot_cfg.get("app_id")
                app_secret = os.getenv(f"FEISHU_APP_SECRET{env_key}") or bot_cfg.get(
                    "app_secret"
                )
                chat_id = bot_cfg.get("chat_id")

                if not app_id or not app_secret:
                    logger.warning(f"机器人 {bot_id} 凭证不足，跳过注册")
                    continue
                sender = FeishuSender(
                    app_id=app_id,
                    app_secret=app_secret,
                    chat_id=chat_id,
                )
                self.register_sender(bot_id, sender)
                logger.info(f"bot {bot_id} loaded from config fallback")
                count += 1
            except Exception as e:
                logger.error(f"初始化机器人 {bot_id} 失败: {e}")
        return count

    def register_sender(
        self, bot_id: str, sender: ChannelSender, channel_code: Optional[int] = None
    ) -> None:
        """
        注册发送器

        参数：
            bot_id: 机器人 ID（用于路由）
            sender: 发送器实例
            channel_code: 渠道代码（可选）
        """
        with self._lock:
            self._senders[bot_id] = sender
            if channel_code is not None:
                self._channel_senders[channel_code] = sender
            logger.info(
                f"注册发送器: bot_id={bot_id}, "
                f"channel={sender.channel_code.get_channel_name(sender.channel_code.value)}"
            )

    def get_sender(self, bot_id: str) -> Optional[ChannelSender]:
        """
        获取发送器

        优先从已注册的 _senders 中查找（向后兼容），
        未命中时通过 BotService 从数据库动态创建并注册。

        参数：
            bot_id: 机器人 ID

        返回：
            Optional[ChannelSender]: 发送器实例，不存在返回 None
        """
        with self._lock:
            sender = self._senders.get(bot_id)
            if sender is not None:
                return sender

        # Fallback: 尝试从 BotService 动态加载单个 bot
        return self._try_load_sender_from_db(bot_id)

    def _try_load_sender_from_db(self, bot_id: str) -> Optional[ChannelSender]:
        """通过 BotService 从数据库加载 Bot 凭证并创建 sender

        仅在 _senders 缓存未命中时调用，创建成功后自动注册到缓存。
        """
        try:
            from src.core.database import get_db_session
            from src.services.bot_service import get_bot_service
            from src.services.channels.feishu.sender import FeishuSender

            with get_db_session() as db:
                svc = get_bot_service(db)
                app_id, app_secret = svc.get_bot_credentials(bot_id)
                if not app_id or not app_secret:
                    return None

                # 尝试获取默认 chat_id（从 Bot 模型）
                bot = svc.get_bot(bot_id)
                chat_id = getattr(bot, "default_chat_id", None) if bot else None

                sender = FeishuSender(
                    app_id=app_id,
                    app_secret=app_secret,
                    chat_id=chat_id,
                )
                self.register_sender(bot_id, sender)
                logger.info(f"通过 BotService 动态加载发送器: bot_id={bot_id}")
                return sender
        except Exception as e:
            logger.error(f"BotService 动态加载发送器失败 bot_id={bot_id}: {e}")
            return None

    def get_sender_by_channel(self, channel_code: int) -> Optional[ChannelSender]:
        """
        根据渠道代码获取发送器

        参数：
            channel_code: 渠道代码

        返回：
            Optional[ChannelSender]: 发送器实例，不存在返回 None
        """
        with self._lock:
            return self._channel_senders.get(channel_code)

    def send(self, bot_id: str, message: SendMessage) -> SendResult:
        """
        发送消息（核心方法）

        参数：
            bot_id: 机器人 ID
            message: 要发送的消息

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        return sender.send(message)

    def _resolve_chat_id(
        self,
        bot_id: str,
        chat_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        if chat_id:
            return chat_id
        try:
            from src.core.database import get_db_session
            from src.services.chat_id_resolver import ChatIdResolver

            with get_db_session() as db:
                resolver = ChatIdResolver(db)
                return resolver.resolve_chat_id(
                    bot_id=bot_id, chat_id=chat_id, parent_id=parent_id
                )
        except Exception as e:
            logger.error(f"SenderService._resolve_chat_id 失败: {e}")
            return chat_id

    def send_text(
        self,
        bot_id: str,
        content: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> SendResult:
        """
        发送文本消息

        参数：
            bot_id: 机器人 ID
            content: 文本内容
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        resolved_chat_id = self._resolve_chat_id(bot_id, chat_id, parent_id)
        return sender.send_text(content, resolved_chat_id, open_id, parent_id=parent_id)

    def send_card(
        self,
        bot_id: str,
        content: str,
        title: Optional[str] = None,
        status: str = "blue",
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> SendResult:
        """
        发送卡片消息

        参数：
            bot_id: 机器人 ID
            content: 卡片内容
            title: 卡片标题
            status: 卡片颜色状态
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        resolved_chat_id = self._resolve_chat_id(bot_id, chat_id, parent_id)
        return sender.send_card(
            content, title, status, resolved_chat_id, open_id, parent_id=parent_id
        )

    def send_image(
        self,
        bot_id: str,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> SendResult:
        """
        发送图片消息

        参数：
            bot_id: 机器人 ID
            file_path: 图片文件路径
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        resolved_chat_id = self._resolve_chat_id(bot_id, chat_id)
        return sender.send_image(file_path, resolved_chat_id, open_id)

    def send_file(
        self,
        bot_id: str,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> SendResult:
        """
        发送文件消息

        参数：
            bot_id: 机器人 ID
            file_path: 文件路径
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        resolved_chat_id = self._resolve_chat_id(bot_id, chat_id)
        return sender.send_file(file_path, resolved_chat_id, open_id)

    def send_audio(
        self,
        bot_id: str,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> SendResult:
        """
        发送音频消息

        参数：
            bot_id: 机器人 ID
            file_path: 音频文件路径
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        resolved_chat_id = self._resolve_chat_id(bot_id, chat_id)
        return sender.send_audio(file_path, resolved_chat_id, open_id)

    def send_video(
        self,
        bot_id: str,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> SendResult:
        """
        发送视频消息

        参数：
            bot_id: 机器人 ID
            file_path: 视频文件路径
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return SendResult.failure_result(f"未找到机器人: {bot_id}")

        resolved_chat_id = self._resolve_chat_id(bot_id, chat_id)
        return sender.send_video(file_path, resolved_chat_id, open_id)

    def send_markdown_doc(
        self, bot_id: str, md_file_path: str, title: Optional[str] = None
    ) -> Optional[str]:
        """
        发送 Markdown 文档

        参数：
            bot_id: 机器人 ID
            md_file_path: Markdown 文件路径
            title: 文档标题

        返回：
            Optional[str]: 文档 URL，失败返回 None
        """
        sender = self.get_sender(bot_id)
        if not sender:
            logger.error(f"未找到机器人: {bot_id}")
            return None

        if hasattr(sender, "send_markdown_doc"):
            return sender.send_markdown_doc(md_file_path, title)
        else:
            logger.error(f"发送器 {bot_id} 不支持 Markdown 文档发送")
            return None

    def list_bots(self) -> list:
        """
        列出所有已注册的机器人

        返回：
            list: 机器人 ID 列表
        """
        with self._lock:
            return list(self._senders.keys())

    def get_status(self, bot_id: str) -> Optional[Dict[str, Any]]:
        """
        获取机器人状态

        参数：
            bot_id: 机器人 ID

        返回：
            Optional[Dict[str, Any]]: 状态信息，不存在返回 None
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return None

        return sender.get_status().to_dict()

    def health_check(self, bot_id: str) -> bool:
        """
        健康检查

        参数：
            bot_id: 机器人 ID

        返回：
            bool: 是否健康
        """
        sender = self.get_sender(bot_id)
        if not sender:
            return False

        return sender.health_check()


# 全局单例
_sender_service: Optional[SenderService] = None
_service_lock = threading.Lock()


def get_sender_service() -> SenderService:
    """
    获取发送服务单例（线程安全）

    返回：
        SenderService: 发送服务实例
    """
    global _sender_service
    if _sender_service is None:
        with _service_lock:
            if _sender_service is None:
                _sender_service = SenderService()
    return _sender_service
