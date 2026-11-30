"""
Bot 统一服务层

替代 allowed_bots + consumer_bot_mappings + bot_config.json，
提供 Bot 查询、凭证获取、消费者绑定关系查询等只读操作。
"""

import logging
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from src.models.bot import Bot
from src.services.consumer_resolver import resolve_consumer_id_or_name

logger = logging.getLogger(__name__)


class BotService:
    """Bot 统一服务层 -- 所有方法均为只读查询"""

    def __init__(self, db: Session):
        self.db = db
        # 缓存 name → consumer_id 映射，避免重复查询
        self._consumer_id_cache: dict = {}

    def _resolve_consumer_id(self, consumer_id_or_name: str) -> str:
        """将 consumer name 解析为真实 consumer_id（带缓存）。

        委托给 consumer_resolver.resolve_consumer_id_or_name()，
        本地仅维护内存缓存以避免重复查询。
        """
        if not consumer_id_or_name:
            return consumer_id_or_name

        cached = self._consumer_id_cache.get(consumer_id_or_name)
        if cached is not None:
            return cached

        resolved = resolve_consumer_id_or_name(consumer_id_or_name, self.db)
        self._consumer_id_cache[consumer_id_or_name] = resolved
        return resolved

    def get_bot(self, bot_id: str) -> Optional[Bot]:
        """获取 Bot 信息

        Args:
            bot_id: Bot 唯一标识

        Returns:
            Bot 实例，不存在时返回 None
        """
        if not bot_id:
            return None

        return (
            self.db.query(Bot)
            .filter(Bot.bot_id == bot_id, Bot.status == "active")
            .first()
        )

    def get_bot_credentials(self, bot_id: str) -> Tuple[str, str]:
        """获取 Bot 凭证，secret 自动解密

        Args:
            bot_id: Bot 唯一标识

        Returns:
            (app_id, app_secret) 元组；Bot 不存在时返回 ("", "")
        """
        bot = self.get_bot(bot_id)
        if not bot:
            logger.warning("获取凭证失败：Bot 不存在 bot_id=%s", bot_id)
            return ("", "")

        return (bot.app_id, bot.get_app_secret())

    def get_default_bot(self, consumer_id: str) -> Optional[Bot]:
        """获取消费者的默认 Bot

        通过 Bot.owner_consumer_id 字段查找该 consumer 拥有的 Bot，
        返回最早注册的活跃 Bot。

        Args:
            consumer_id: 消费者唯一标识

        Returns:
            默认 Bot 实例，未配置时返回 None
        """
        if not consumer_id:
            return None

        return (
            self.db.query(Bot)
            .filter(
                Bot.owner_consumer_id == consumer_id,
                Bot.status == "active",
            )
            .order_by(Bot.created_at.asc())
            .first()
        )

    def get_consumer_bots(self, consumer_id: str) -> List[Bot]:
        """获取消费者绑定的所有 Bot

        Args:
            consumer_id: 消费者唯一标识

        Returns:
            Bot 列表，无绑定时返回空列表
        """
        if not consumer_id:
            return []

        bot_ids = self.get_consumer_bot_ids(consumer_id)
        if not bot_ids:
            return []

        return list(
            self.db.query(Bot)
            .filter(Bot.bot_id.in_(bot_ids), Bot.status == "active")
            .all()
        )

    def get_bot_chats(self, consumer_id: str, bot_id: str) -> List[str]:
        """获取消费者与某 Bot 的所有绑定会话记录

        注意：由于 consumer_bot_bindings 表已废弃，此方法现在仅验证访问权限，
        不再返回历史会话记录。如需会话管理，请使用 Chat 表。

        Args:
            consumer_id: 消费者唯一标识
            bot_id: Bot 唯一标识

        Returns:
            会话 ID 列表（当前仅返回 default_chat_id，如无则返回空列表）
        """
        if not consumer_id or not bot_id:
            return []

        # 验证访问权限
        if not self.can_consumer_access_bot(consumer_id, bot_id):
            return []

        # 返回 Bot 的默认会话 ID
        bot = self.get_bot(bot_id)
        if bot and bot.default_chat_id:
            return [bot.default_chat_id]
        return []

    def get_default_chat(self, consumer_id: str) -> Optional[str]:
        """获取消费者的默认会话 ID

        Args:
            consumer_id: 消费者唯一标识

        Returns:
            默认会话 ID，未配置时返回 None
        """
        if not consumer_id:
            return None

        # 获取消费者的默认 Bot
        bot = self.get_default_bot(consumer_id)
        if not bot:
            return None

        # 返回 Bot 的默认会话 ID
        return bot.default_chat_id

    def can_consumer_access_bot(self, consumer_id: str, bot_id: str) -> bool:
        """检查消费者是否有权访问某 Bot

        通过 Bot.owner_consumer_id 字段判断访问权限。

        Args:
            consumer_id: 消费者唯一标识
            bot_id: Bot 唯一标识

        Returns:
            True 表示有权访问
        """
        if not consumer_id or not bot_id:
            return False

        exists = (
            self.db.query(Bot.bot_id)
            .filter(
                Bot.bot_id == bot_id,
                Bot.owner_consumer_id == consumer_id,
                Bot.status == "active",
            )
            .first()
        )
        return exists is not None

    def get_system_default_bot(self) -> Optional[Bot]:
        """获取系统级默认 Bot（无需 consumer 上下文）

        规则：最早注册的活跃 Bot
        """
        return (
            self.db.query(Bot)
            .filter(Bot.status == "active")
            .order_by(Bot.created_at.asc())
            .first()
        )

    def get_consumer_bot_ids(self, consumer_id: str) -> List[str]:
        """获取消费者绑定的所有 bot_id 列表（供 RPA 使用）

        通过 Bot.owner_consumer_id 字段查询该 consumer 拥有的所有活跃 Bot。
        支持传入 consumer_id 或 consumer name，自动解析。

        Args:
            consumer_id: 消费者唯一标识或名称

        Returns:
            bot_id 字符串列表，无绑定时返回空列表
        """
        if not consumer_id:
            return []

        resolved_id = self._resolve_consumer_id(consumer_id)

        rows = (
            self.db.query(Bot.bot_id)
            .filter(
                Bot.owner_consumer_id == resolved_id,
                Bot.status == "active",
            )
            .all()
        )
        return [row[0] for row in rows]

    def register_bot(self, **kwargs) -> Bot:
        """注册新 Bot（含凭证加密）"""
        from src.core.channels import ChannelCode

        # auto resolve channel code if not given
        if "channel_code" not in kwargs and "channel_name" in kwargs:
            c_name = kwargs["channel_name"].lower()
            if c_name == "feishu":
                kwargs["channel_code"] = ChannelCode.FEISHU.value
            elif c_name == "dingtalk":
                kwargs["channel_code"] = ChannelCode.DINGTALK.value
            elif c_name == "wecom":
                kwargs["channel_code"] = ChannelCode.WECOM.value
            else:
                kwargs["channel_code"] = ChannelCode.UNKNOWN.value

        bot = Bot(**{k: v for k, v in kwargs.items() if k != "app_secret"})
        if "app_secret" in kwargs:
            bot.set_app_secret(kwargs["app_secret"])
        self.db.add(bot)
        self.db.commit()
        self.db.refresh(bot)
        return bot

    def update_bot(self, bot_id: str, **kwargs) -> Optional[Bot]:
        """更新 Bot 配置"""
        bot = self.get_bot(bot_id)
        if not bot:
            return None

        for k, v in kwargs.items():
            if k == "app_secret":
                bot.set_app_secret(v)
            else:
                setattr(bot, k, v)
        self.db.commit()
        self.db.refresh(bot)
        return bot

    def deactivate_bot(self, bot_id: str) -> bool:
        """停用 Bot"""
        bot = self.get_bot(bot_id)
        if not bot:
            return False
        bot.status = "inactive"
        self.db.commit()
        return True

    def get_bots_by_chat(self, chat_id: str) -> List[Bot]:
        """反查：某 chat 关联了哪些活跃 bot

        注意：由于 consumer_bot_bindings 表已废弃，此方法现在通过 Bot.default_chat_id 查询。
        """
        bots = (
            self.db.query(Bot)
            .filter(
                Bot.default_chat_id == chat_id,
                Bot.status == "active",
            )
            .all()
        )
        return bots

    def get_consumers_by_bot(self, bot_id: str) -> List[str]:
        """反查：某 bot_id 关联了哪些 consumer_id

        通过 Bot.owner_consumer_id 字段查询。
        """
        bot = self.get_bot(bot_id)
        if not bot or not bot.owner_consumer_id:
            return []
        return [bot.owner_consumer_id]


def get_bot_service(db: Session) -> BotService:
    """工厂函数：创建 BotService 实例

    Args:
        db: SQLAlchemy Session

    Returns:
        BotService 实例
    """
    return BotService(db=db)
