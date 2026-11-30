"""
渠道配置管理模块

支持从环境变量和数据库加载 Bot 配置，管理多渠道凭证。
参考废弃项目：start/projects/feishu_gateway/core/config.py

迁移说明：
- 保留多 Bot 凭证管理功能
- 从环境变量加载凭证
- 支持从数据库加载 Bot 配置
- 为将来多渠道扩展预留接口
"""

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

logger = logging.getLogger(__name__)


@dataclass
class BotCredentials:
    """Bot 凭证数据类"""

    bot_id: str
    app_id: str
    app_secret: str
    channel: str = "feishu"  # 默认渠道为飞书
    consumer_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        """初始化后处理，验证凭证完整性"""
        if not self.app_id or not self.app_secret:
            raise ValueError(f"Bot {self.bot_id} 缺少必要的凭证信息")


@dataclass
class BotConfig:
    """Bot 配置数据类"""

    bot_id: str
    env_suffix: Optional[str] = None
    projects: List[str] = field(default_factory=list)
    chat_id: Optional[str] = None
    consumer_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, bot_id: str, data: Dict[str, Any]) -> "BotConfig":
        """从字典创建 BotConfig"""
        return cls(
            bot_id=bot_id,
            env_suffix=data.get("env_suffix"),
            projects=data.get("projects", []),
            chat_id=data.get("chat_id"),
            consumer_id=data.get("consumer_id"),
            metadata=data.get("metadata", {}),
        )


class ChannelConfig:
    """渠道配置管理类

    功能：
    1. 从环境变量加载 Bot 凭证
    2. 从 JSON 配置文件加载 Bot 配置
    3. 从数据库加载 Bot 配置（预留接口）
    4. 支持多渠道扩展
    """

    def __init__(self, project_root: Optional[Path] = None):
        """初始化配置管理器

        Args:
            project_root: 项目根目录，默认为当前文件向上三级
        """
        if project_root is None:
            self.project_root = Path(__file__).parent.parent.parent
        else:
            self.project_root = project_root

        # 配置文件路径
        self.config_dir = self.project_root / "configs"
        self.env_file = self.config_dir / ".env"
        self.bot_config_file = self.config_dir / "bot_config.json"

        # 加载环境变量
        if self.env_file.exists():
            load_dotenv(self.env_file)
            logger.info(f"已加载环境变量文件: {self.env_file}")
        else:
            logger.warning(f"环境变量文件不存在: {self.env_file}")

        # 缓存
        self._bot_configs: Dict[str, BotConfig] = {}
        self._credentials_cache: Dict[str, BotCredentials] = {}

        # 初始化时加载配置：优先数据库，fallback 到 JSON
        self._load_config()

    def _load_config(self):
        """加载配置：优先从数据库加载，失败时 fallback 到 JSON 静态配置"""
        db_configs = self._load_from_database()
        if db_configs:
            self._bot_configs = db_configs
            logger.info(f"已从数据库加载 {len(db_configs)} 个 Bot 配置")
            # 数据库模式下，default_bot 和 auto_save_chat_id 使用默认值
            # 后续可扩展为从数据库配置表读取
            if not hasattr(self, "_default_bot"):
                self._default_bot = None
            if not hasattr(self, "_auto_save_chat_id"):
                self._auto_save_chat_id = True
        else:
            logger.info("数据库加载 Bot 配置失败或为空，fallback 到 JSON 静态配置")
            self._load_static_config()

    def _load_static_config(self):
        """加载静态配置文件（bot_config.json）"""
        if self.bot_config_file.exists():
            try:
                with open(self.bot_config_file, "r", encoding="utf-8") as f:
                    config_data = json.load(f)

                bots_data = config_data.get("bots", {})
                for bot_id, bot_data in bots_data.items():
                    self._bot_configs[bot_id] = BotConfig.from_dict(bot_id, bot_data)

                logger.info(f"已加载 {len(self._bot_configs)} 个 Bot 配置")

                # 设置默认 Bot
                self._default_bot = config_data.get("default_bot")
                self._auto_save_chat_id = config_data.get("auto_save_chat_id", True)

            except Exception as e:
                logger.error(f"加载 Bot 配置文件失败: {e}")
                self._bot_configs = {}
                self._default_bot = None
                self._auto_save_chat_id = True
        else:
            logger.warning(f"Bot 配置文件不存在: {self.bot_config_file}")
            self._bot_configs = {}
            self._default_bot = None
            self._auto_save_chat_id = True

    def get_bot_credentials(
        self, bot_id: str, channel: str = "feishu"
    ) -> BotCredentials:
        """获取 Bot 凭证

        优先级：
        1. 环境变量（FEISHU_APP_ID_{BOT_ID} 或 FEISHU_APP_ID）
        2. 默认凭证（FEISHU_APP_ID, FEISHU_APP_SECRET）

        Args:
            bot_id: Bot ID
            channel: 渠道类型（默认 feishu）

        Returns:
            BotCredentials 对象

        Raises:
            ValueError: 凭证不存在或不完整
        """
        # 检查缓存
        cache_key = f"{channel}:{bot_id}"
        if cache_key in self._credentials_cache:
            return self._credentials_cache[cache_key]

        # 从环境变量获取凭证
        app_id = None
        app_secret = None

        # 尝试获取特定 Bot 的凭证
        if channel == "feishu":
            # 尝试 Bot 特定环境变量
            bot_config = self._bot_configs.get(bot_id)
            if bot_config and bot_config.env_suffix:
                app_id = os.getenv(f"FEISHU_APP_ID_{bot_config.env_suffix}")
                app_secret = os.getenv(f"FEISHU_APP_SECRET_{bot_config.env_suffix}")

            # 如果没有找到，尝试直接使用 bot_id
            if not app_id:
                app_id = os.getenv(f"FEISHU_APP_ID_{bot_id.upper()}")
                app_secret = os.getenv(f"FEISHU_APP_SECRET_{bot_id.upper()}")

            # 最后尝试默认凭证
            if not app_id:
                app_id = os.getenv("FEISHU_APP_ID")
                app_secret = os.getenv("FEISHU_APP_SECRET")

        # 验证凭证
        if not app_id or not app_secret:
            raise ValueError(
                f"无法找到 Bot {bot_id} ({channel}) 的凭证。"
                f"请配置环境变量 FEISHU_APP_ID_{bot_id.upper()} 或 FEISHU_APP_ID"
            )

        # 创建凭证对象
        credentials = BotCredentials(
            bot_id=bot_id,
            app_id=app_id,
            app_secret=app_secret,
            channel=channel,
            consumer_id=self._bot_configs.get(
                bot_id, BotConfig(bot_id=bot_id)
            ).consumer_id,
        )

        # 缓存凭证
        self._credentials_cache[cache_key] = credentials
        logger.info(f"已加载 Bot {bot_id} 的凭证")

        return credentials

    def get_bot_config(self, bot_id: str) -> Optional[BotConfig]:
        """获取 Bot 配置

        Args:
            bot_id: Bot ID

        Returns:
            BotConfig 对象，不存在返回 None
        """
        return self._bot_configs.get(bot_id)

    def get_all_bot_configs(self) -> Dict[str, BotConfig]:
        """获取所有 Bot 配置

        Returns:
            所有 Bot 配置的字典
        """
        return self._bot_configs.copy()

    def get_default_bot(self) -> Optional[str]:
        """获取默认 Bot ID

        Returns:
            默认 Bot ID，未设置返回 None
        """
        return self._default_bot

    def get_bot_by_project(self, project: str) -> Optional[str]:
        """根据项目名称获取对应的 Bot ID

        Args:
            project: 项目名称

        Returns:
            Bot ID，未找到返回 None
        """
        for bot_id, bot_config in self._bot_configs.items():
            if project in bot_config.projects:
                return bot_id
        return None

    def get_bot_chat_id(self, bot_id: str) -> Optional[str]:
        """获取 Bot 对应的聊天 ID

        Args:
            bot_id: Bot ID

        Returns:
            聊天 ID，未配置返回 None
        """
        bot_config = self._bot_configs.get(bot_id)
        return bot_config.chat_id if bot_config else None

    def is_auto_save_chat_id(self) -> bool:
        """是否自动保存聊天 ID

        Returns:
            是否自动保存
        """
        return self._auto_save_chat_id

    def _load_from_database(self) -> Dict[str, BotConfig]:
        """从数据库加载 Bot 配置，替代 bot_config.json

        Returns:
            {bot_id: BotConfig} 字典，加载失败返回空字典
        """
        try:
            from src.core.database import get_db_session
            from src.models.bot import Bot

            session = get_db_session()
            try:
                # 查询所有 active 的 bot
                bots = session.query(Bot).filter(Bot.status == "active").all()
                if not bots:
                    logger.info("数据库中没有 active 状态的 Bot 记录")
                    return {}

                configs: Dict[str, BotConfig] = {}
                for bot in bots:
                    # 从 bot.config 中提取扩展配置（projects、chat_id 等）
                    bot_meta = bot.config or {}
                    configs[bot.bot_id] = BotConfig(
                        bot_id=bot.bot_id,
                        env_suffix=bot_meta.get("env_suffix"),
                        projects=bot_meta.get("projects", []),
                        chat_id=bot_meta.get("chat_id"),
                        consumer_id=bot.owner_consumer_id,
                        metadata=bot_meta,
                    )

                return configs
            finally:
                session.close()

        except Exception as e:
            logger.warning(f"从数据库加载 Bot 配置失败: {e}")
            return {}

    def reload_config(self):
        """重新加载配置（优先数据库，fallback 到 JSON）"""
        self._bot_configs.clear()
        self._credentials_cache.clear()
        self._load_config()
        logger.info("配置已重新加载")


# 全局配置单例
_channel_config: Optional[ChannelConfig] = None


def get_channel_config() -> ChannelConfig:
    """获取全局渠道配置单例

    Returns:
        ChannelConfig 实例
    """
    global _channel_config
    if _channel_config is None:
        _channel_config = ChannelConfig()
    return _channel_config


def reset_channel_config():
    """重置全局配置（主要用于测试）"""
    global _channel_config
    _channel_config = None
