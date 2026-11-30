"""
渠道代码管理模块

使用数字 code 管理渠道，提供更好的稳定性和扩展性。

设计原则：
1. 数字 code 不可变（渠道名称可变）
2. 预留数字段用于未来扩展
3. 支持双向转换（code ↔ 渠道）
4. 类型安全，避免硬编码数字

使用示例：
    from src.core.channels import ChannelCode, ChannelConfig

    # 推荐：使用枚举
    bot = ChannelCode.FEISHU.create_bot_id("ops")

    # 推荐：使用数字 code
    if channel_code == ChannelCode.FEISHU:  # 类型安全
        ...

    if channel_code == 1:  # 也是可以的
        ...
"""

import logging
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class ChannelCode(IntEnum):
    """
    渠道数字代码枚举

    使用数字的优势：
    1. 存储效率高（数据库索引更快）
    2. 国际化友好（数字通用）
    3. 稳定性好（code 不变，名称可调整）
    4. 易于扩展（预留数字段）

    数字段分配：
    - 1-9:      主要 IM 平台
    - 10-49:    扩展 IM 平台
    - 50-99:    内部/测试渠道
    - 100-199:  自定义渠道
    """

    # 主要 IM 平台 (1-9)
    FEISHU = 1  # 飞书
    DINGTALK = 2  # 钉钉
    WECOM = 3  # 企业微信
    SLACK = 4  # Slack
    DISCORD = 5  # Discord
    TELEGRAM = 6  # Telegram

    # 预留扩展 (10-49)
    _RESERVED_10 = 10
    _RESERVED_11 = 11
    # ...

    @classmethod
    def is_valid(cls, value: int) -> bool:
        """检查数字 code 是否有效"""
        try:
            cls(value)
            return True
        except ValueError:
            return False

    @classmethod
    def get_channel_name(cls, code: int) -> Optional[str]:
        """获取数字 code 对应的渠道名称"""
        name_mapping = {
            cls.FEISHU: "feishu",
            cls.DINGTALK: "dingtalk",
            cls.WECOM: "wecom",
            cls.SLACK: "slack",
            cls.DISCORD: "discord",
            cls.TELEGRAM: "telegram",
        }
        return name_mapping.get(code)

    @classmethod
    def from_name(cls, name: str) -> Optional["ChannelCode"]:
        """从渠道名称获取 code"""
        name_mapping = {
            "feishu": cls.FEISHU,
            "dingtalk": cls.DINGTALK,
            "wecom": cls.WECOM,
            "slack": cls.SLACK,
            "discord": cls.DISCORD,
            "telegram": cls.TELEGRAM,
        }
        return name_mapping.get(name.lower())

    @classmethod
    def get_all_active(cls) -> List[int]:
        """获取所有活跃的渠道代码"""
        return [cls.FEISHU, cls.DINGTALK, cls.WECOM]

    def create_bot_id(self, bot_name: str) -> str:
        """创建带渠道前缀的 bot_id"""
        channel_name = self.get_channel_name(self.value)
        return f"{channel_name}_{bot_name}"

    def get_display_name(self) -> str:
        """获取显示名称"""
        display_names = {
            self.FEISHU: "飞书",
            self.DINGTALK: "钉钉",
            self.WECOM: "企业微信",
            self.SLACK: "Slack",
            self.DISCORD: "Discord",
            self.TELEGRAM: "Telegram",
        }
        return display_names.get(self.value, f"Channel{self.value}")

    def get_emoji(self) -> str:
        """获取渠道对应的 Emoji"""
        emojis = {
            self.FEISHU: "🚀",
            self.DINGTALK: "⚙️",
            self.WECOM: "💼",
            self.SLACK: "💬",
            self.DISCORD: "🎮",
            self.TELEGRAM: "✈️",
        }
        return emojis.get(self.value, "❓")


class ChannelType(str, Enum):
    """
    Bot 类型枚举

    区分 Bot 的能力类型
    """

    SEND = "send"  # 只发送
    RECEIVE = "receive"  # 只接收
    BOTH = "both"  # 双向
    MONITOR = "monitor"  # 监控只读


class MessageDirection(str, Enum):
    """
    消息方向枚举

    用于追踪消息流向
    """

    INBOUND = "inbound"  # 从 IM 平台接收
    OUTBOUND = "outbound"  # 发送到 IM 平台
    ROUTED = "routed"  # 跨平台路由


@dataclass
class ChannelConfig:
    """
    渠道配置

    存储单个渠道的配置信息
    """

    code: ChannelCode  # 数字代码
    channel_name: str  # 渠道名称（用于向后兼容）
    display_name: str  # 显示名称
    emoji: str  # Emoji 图标
    webhook_path: str  # Webhook 路径
    api_base_url: str  # API 基础 URL
    support_inbound: bool  # 支持接收
    support_outbound: bool  # 支持发送
    max_message_size: int  # 最大消息大小
    supported_types: List[str]  # 支持的消息类型

    # 能力声明
    supports_text: bool = True
    supports_card: bool = False
    supports_image: bool = False
    supports_file: bool = False
    supports_audio: bool = False
    supports_video: bool = False
    supports_markdown: bool = False

    def __post_init__(self):
        """初始化后验证"""
        if self.code == ChannelCode.FEISHU:
            self.supports_card = True
            self.supports_markdown = True


class ChannelRegistry:
    """
    渠道注册表

    管理所有渠道的配置和元数据
    """

    _configs: Dict[ChannelCode, ChannelConfig] = {}

    @classmethod
    def register(cls, config: ChannelConfig):
        """注册渠道配置"""
        cls._configs[config.code] = config
        logger.info(f"Registered channel: {config.code} ({config.display_name})")

    @classmethod
    def get_config(cls, code: ChannelCode) -> Optional[ChannelConfig]:
        """获取渠道配置"""
        return cls._configs.get(code)

    @classmethod
    def get_config_by_name(cls, name: str) -> Optional[ChannelConfig]:
        """通过渠道名称获取配置"""
        code = ChannelCode.from_name(name)
        return cls.get_config(code) if code else None

    @classmethod
    def get_all_configs(cls) -> List[ChannelConfig]:
        """获取所有渠道配置"""
        return list(cls._configs.values())

    @classmethod
    def is_inbound_supported(cls, code: ChannelCode) -> bool:
        """检查渠道是否支持接收"""
        config = cls.get_config(code)
        return config.support_inbound if config else False

    @classmethod
    def is_outbound_supported(cls, code: ChannelCode) -> bool:
        """检查渠道是否支持发送"""
        config = cls.get_config(code)
        return config.support_outbound if config else False

    @classmethod
    def initialize_default_configs(cls):
        """初始化默认渠道配置"""
        # 飞书 (code=1)
        cls.register(
            ChannelConfig(
                code=ChannelCode.FEISHU,
                channel_name="feishu",
                display_name="飞书",
                emoji="🚀",
                webhook_path="/webhook/feishu",
                api_base_url="https://open.feishu.cn/open-apis",
                support_inbound=True,
                support_outbound=True,
                max_message_size=2 * 1024 * 1024,  # 2MB
                supported_types=[
                    "text",
                    "post",
                    "card",
                    "interactive",
                    "image",
                    "file",
                    "audio",
                    "video",
                ],
            )
        )

        # 钉钉 (code=2)
        cls.register(
            ChannelConfig(
                code=ChannelCode.DINGTALK,
                channel_name="dingtalk",
                display_name="钉钉",
                emoji="⚙️",
                webhook_path="/webhook/dingtalk",
                api_base_url="https://api.dingtalk.com",
                support_inbound=True,
                support_outbound=True,
                max_message_size=2 * 1024 * 1024,
                supported_types=["text", "markdown", "image", "file"],
            )
        )

        # 企业微信 (code=3)
        cls.register(
            ChannelConfig(
                code=ChannelCode.WECOM,
                channel_name="wecom",
                display_name="企业微信",
                emoji="💼",
                webhook_path="/webhook/wecom",
                api_base_url="https://qyapi.weixin.qq.com",
                support_inbound=True,
                support_outbound=True,
                max_message_size=2 * 1024 * 1024,
                supported_types=["text", "image", "file", "video"],
            )
        )


# 初始化默认配置
ChannelRegistry.initialize_default_configs()


# 便捷函数
def get_channel_display_name(code: int) -> str:
    """获取渠道显示名称（便捷函数）"""
    return ChannelCode(code).get_display_name()


def get_channel_emoji(code: int) -> str:
    """获取渠道 Emoji（便捷函数）"""
    return ChannelCode(code).get_emoji()


def get_channel_name(code: int) -> Optional[str]:
    """获取渠道名称（便捷函数）"""
    return ChannelCode.get_channel_name(code)


def channel_name_to_code(name: str) -> Optional[int]:
    """渠道名称转 code（便捷函数）"""
    code = ChannelCode.from_name(name)
    return code.value if code else None


def is_valid_channel_code(value: int) -> bool:
    """验证渠道代码（便捷函数）"""
    return ChannelCode.is_valid(value)
