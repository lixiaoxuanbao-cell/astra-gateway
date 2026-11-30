"""
渠道发送器基类模块

定义所有渠道发送器的统一接口和数据结构。

设计原则：
1. 使用抽象基类确保所有渠道实现一致的接口
2. 统一消息发送格式，便于调用方使用
3. 类型安全，使用完整的类型注解
4. 不可变数据结构，避免意外修改

使用示例：
    from src.services.channels.base.channel_sender import (
        ChannelSender,
        SendResult,
        SendMessage
    )
    from src.core.channels import ChannelCode

    class FeishuSender(ChannelSender):
        channel_code = ChannelCode.FEISHU

        def send(self, message: SendMessage) -> SendResult:
            # 实现发送逻辑
            pass
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

# 导入渠道代码枚举
from src.core.channels import ChannelCode

logger = logging.getLogger(__name__)


class MessageType(str, Enum):
    """
    消息类型枚举

    定义所有支持的消息类型
    """

    TEXT = "text"  # 纯文本消息
    POST = "post"  # 富文本消息
    CARD = "card"  # 交互式卡片
    IMAGE = "image"  # 图片
    FILE = "file"  # 文件
    AUDIO = "audio"  # 音频
    VIDEO = "video"  # 视频
    MARKDOWN = "markdown"  # Markdown（将转换为文档或卡片）


class SendStatus(str, Enum):
    """
    发送状态枚举

    定义消息发送的可能状态
    """

    SUCCESS = "success"  # 发送成功
    FAILED = "failed"  # 发送失败
    RATE_LIMITED = "rate_limited"  # 被限流
    TIMEOUT = "timeout"  # 超时
    RETRYING = "retrying"  # 重试中
    SKIPPED = "skipped"  # 无目标接收者，静默跳过（如实记录，不冒充成功）


@dataclass(frozen=True)
class SendResult:
    """
    发送结果数据类（不可变）

    表示消息发送的结果信息

    属性：
        success: 是否成功
        status: 发送状态（SendStatus 枚举）
        message_id: 平台返回的消息 ID（成功时）
        platform_message_id: 平台原始消息 ID
        error_code: 错误代码（失败时）
        error_message: 错误信息（失败时）
        timestamp: 发送时间戳
        retry_count: 重试次数
        raw_response: 原始响应数据（用于调试）

    不可变性：使用 frozen=True 确保创建后无法修改
    """

    success: bool
    status: SendStatus
    timestamp: datetime = field(default_factory=datetime.now)
    message_id: Optional[str] = None
    platform_message_id: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    retry_count: int = 0
    raw_response: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "success": self.success,
            "status": self.status.value,
            "timestamp": self.timestamp.isoformat(),
            "message_id": self.message_id,
            "platform_message_id": self.platform_message_id,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "retry_count": self.retry_count,
        }

    @classmethod
    def success_result(
        cls, message_id: str, platform_message_id: str = None
    ) -> "SendResult":
        """创建成功结果（便捷方法）"""
        return cls(
            success=True,
            status=SendStatus.SUCCESS,
            message_id=message_id,
            platform_message_id=platform_message_id,
        )

    @classmethod
    def failure_result(cls, error_message: str, error_code: str = None) -> "SendResult":
        """创建失败结果（便捷方法）"""
        return cls(
            success=False,
            status=SendStatus.FAILED,
            error_message=error_message,
            error_code=error_code,
        )


@dataclass(frozen=True)
class SendMessage:
    """
    发送消息数据类（不可变）

    表示要发送的消息

    属性：
        message_type: 消息类型（MessageType 枚举）
        content: 消息内容（文本或 JSON 字符串）
        title: 可选的标题（用于卡片或文档）
        chat_id: 目标聊天 ID
        open_id: 目标用户 Open ID（点对点消息）
        file_path: 文件路径（用于文件、图片、音频、视频）
        options: 额外选项（如卡片颜色、视频缩略图等）
        metadata: 元数据（用于追踪和调试）

    不可变性：使用 frozen=True 确保创建后无法修改
    """

    message_type: MessageType
    content: str
    title: Optional[str] = None
    chat_id: Optional[str] = None
    open_id: Optional[str] = None
    file_path: Optional[str] = None
    parent_id: Optional[str] = None
    options: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        """初始化后验证"""
        # 验证必需字段
        if not self.content and not self.file_path:
            raise ValueError("content 或 file_path 必须提供其一")

        # 验证接收者
        if not self.chat_id and not self.open_id:
            # 允许使用默认配置的接收者
            pass

        # 验证文件类型消息
        if self.message_type in (
            MessageType.IMAGE,
            MessageType.FILE,
            MessageType.AUDIO,
            MessageType.VIDEO,
        ):
            if not self.file_path:
                raise ValueError(
                    f"{self.message_type.value} 类型的消息必须提供 file_path"
                )

    def get_receiver(self) -> tuple[str, str]:
        """
        获取接收者信息

        返回：
            tuple: (receiver_type, receiver_id)
                - receiver_type: "chat_id" 或 "open_id"
                - receiver_id: 对应的 ID
        """
        if self.chat_id:
            return "chat_id", self.chat_id
        if self.open_id:
            return "open_id", self.open_id
        return None, None

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "message_type": self.message_type.value,
            "content": self.content,
            "title": self.title,
            "chat_id": self.chat_id,
            "open_id": self.open_id,
            "file_path": self.file_path,
            "options": self.options,
            "metadata": self.metadata,
        }

    @classmethod
    def text_message(
        cls,
        content: str,
        chat_id: str = None,
        open_id: str = None,
        parent_id: str = None,
    ) -> "SendMessage":
        """创建文本消息（便捷方法）"""
        return cls(
            message_type=MessageType.TEXT,
            content=content,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )

    @classmethod
    def card_message(
        cls,
        content: str,
        title: str = None,
        status: str = "blue",
        chat_id: str = None,
        open_id: str = None,
        parent_id: str = None,
    ) -> "SendMessage":
        """创建卡片消息（便捷方法）"""
        return cls(
            message_type=MessageType.CARD,
            content=content,
            title=title,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
            options={"status": status},
        )

    @classmethod
    def image_message(
        cls,
        file_path: str,
        chat_id: str = None,
        open_id: str = None,
        parent_id: str = None,
    ) -> "SendMessage":
        """创建图片消息（便捷方法）"""
        return cls(
            message_type=MessageType.IMAGE,
            content="",
            file_path=file_path,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )

    @classmethod
    def file_message(
        cls,
        file_path: str,
        chat_id: str = None,
        open_id: str = None,
        parent_id: str = None,
    ) -> "SendMessage":
        """创建文件消息（便捷方法）"""
        return cls(
            message_type=MessageType.FILE,
            content="",
            file_path=file_path,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )


@dataclass(frozen=True)
class ChannelStatus:
    """
    渠道状态数据类（不可变）

    表示发送渠道的当前状态

    属性：
        available: 是否可用
        healthy: 是否健康（连接正常）
        rate_limited: 是否被限流
        rate_limit_reset: 限流重置时间
        queue_size: 发送队列大小
        last_error: 最后一次错误信息
        last_success_time: 最后一次成功时间
        statistics: 统计信息（成功数、失败数等）

    不可变性：使用 frozen=True 确保创建后无法修改
    """

    available: bool = True
    healthy: bool = True
    rate_limited: bool = False
    rate_limit_reset: Optional[datetime] = None
    queue_size: int = 0
    last_error: Optional[str] = None
    last_success_time: Optional[datetime] = None
    statistics: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "available": self.available,
            "healthy": self.healthy,
            "rate_limited": self.rate_limited,
            "rate_limit_reset": (
                self.rate_limit_reset.isoformat() if self.rate_limit_reset else None
            ),
            "queue_size": self.queue_size,
            "last_error": self.last_error,
            "last_success_time": (
                self.last_success_time.isoformat() if self.last_success_time else None
            ),
            "statistics": self.statistics,
        }


class ChannelSender(ABC):
    """
    渠道发送器抽象基类

    所有渠道的发送器必须继承此类并实现所有抽象方法。

    设计模式：适配器模式
    - 将统一的发送接口适配为各平台特定的 API 调用
    - 提供统一的接口供上层调用

    使用方式：
        1. 继承 ChannelSender
        2. 设置 channel_code 类属性
        3. 实现 send() 核心方法
        4. 可选：实现批量发送、状态查询等方法
    """

    # 子类必须设置此属性
    channel_code: ChannelCode

    @abstractmethod
    def send(self, message: SendMessage) -> SendResult:
        """
        发送消息（核心方法）

        子类必须实现此方法，用于发送消息到对应平台。

        参数：
            message: 要发送的消息（SendMessage 对象）

        返回：
            SendResult: 发送结果

        抛出：
            ValueError: 消息格式无效或缺少必需字段
            ConnectionError: 连接失败
            TimeoutError: 发送超时

        注意事项：
            - 应捕获平台特定的异常并转换为标准异常
            - 应验证必需字段的存在
            - 应记录发送失败的详细信息
            - 应实现重试机制
        """

    def send_text(
        self,
        content: str,
        chat_id: str = None,
        open_id: str = None,
        parent_id: str = None,
    ) -> SendResult:
        """
        发送文本消息（便捷方法）

        参数：
            content: 文本内容
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID
            parent_id: 父消息 ID
        """
        message = SendMessage(
            message_type=MessageType.TEXT,
            content=content,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
        )
        return self.send(message)

    def send_card(
        self,
        content: str,
        title: str = None,
        status: str = "blue",
        chat_id: str = None,
        open_id: str = None,
        parent_id: str = None,
    ) -> SendResult:
        """
        发送卡片消息（便捷方法）

        参数：
            content: 卡片内容
            title: 卡片标题
            status: 卡片颜色状态
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID
            parent_id: 父消息 ID
        """
        message = SendMessage(
            message_type=MessageType.CARD,
            content=content,
            title=title,
            chat_id=chat_id,
            open_id=open_id,
            parent_id=parent_id,
            options={"status": status},
        )
        return self.send(message)

    def send_image(
        self, file_path: str, chat_id: str = None, open_id: str = None
    ) -> SendResult:
        """
        发送图片消息（便捷方法）

        参数：
            file_path: 图片文件路径
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        message = SendMessage.image_message(file_path, chat_id, open_id)
        return self.send(message)

    def send_file(
        self, file_path: str, chat_id: str = None, open_id: str = None
    ) -> SendResult:
        """
        发送文件消息（便捷方法）

        参数：
            file_path: 文件路径
            chat_id: 目标聊天 ID
            open_id: 目标用户 Open ID

        返回：
            SendResult: 发送结果
        """
        message = SendMessage.file_message(file_path, chat_id, open_id)
        return self.send(message)

    def send_batch(self, messages: List[SendMessage]) -> List[SendResult]:
        """
        批量发送消息（可选实现）

        子类可以重写此方法实现更高效的批量发送。

        默认实现：逐个发送

        参数：
            messages: 消息列表

        返回：
            List[SendResult]: 发送结果列表
        """
        return [self.send(msg) for msg in messages]

    def get_status(self) -> ChannelStatus:
        """
        获取渠道状态

        子类可以重写此方法提供更详细的状态信息。

        返回：
            ChannelStatus: 渠道状态对象
        """
        return ChannelStatus(
            available=True,
            healthy=self.health_check(),
        )

    def health_check(self) -> bool:
        """
        健康检查

        检查发送服务是否正常运行。子类可以重写此方法实现自定义检查。

        默认实现：返回 True（假设服务正常）

        可能的检查项：
            - API 连接是否正常
            - 凭证是否有效
            - 是否被限流
            - 配置是否完整

        返回：
            bool: True 表示健康，False 表示不健康
        """
        return True

    def get_supported_message_types(self) -> List[str]:
        """
        获取支持的消息类型

        子类可以重写此方法声明支持的消息类型。

        返回：
            List[str]: 支持的消息类型列表
        """
        return [MessageType.TEXT.value]

    def handle_send_error(self, error: Exception, message: SendMessage) -> None:
        """
        处理发送错误

        子类可以重写此方法实现自定义错误处理。

        参数：
            error: 发生的异常
            message: 待发送的消息

        默认行为：记录错误日志
        """
        logger.error(
            f"发送消息时发生错误 - 渠道:{self.channel_code.get_channel_name(self.channel_code.value)}, "
            f"消息类型:{message.message_type.value}, "
            f"错误类型:{type(error).__name__}, "
            f"错误信息:{str(error)}"
        )


class ChannelSenderFactory:
    """
    渠道发送器工厂

    用于创建和管理渠道发送器实例。

    使用示例：
        factory = ChannelSenderFactory()
        feishu_sender = factory.create_sender(ChannelCode.FEISHU, config={...})
    """

    _senders: Dict[ChannelCode, type] = {}

    @classmethod
    def register(cls, channel_code: ChannelCode, sender_class: type) -> None:
        """
        注册发送器类

        参数：
            channel_code: 渠道代码
            sender_class: 发送器类（必须继承 ChannelSender）
        """
        if not issubclass(sender_class, ChannelSender):
            raise TypeError(f"{sender_class} 必须继承 ChannelSender")

        cls._senders[channel_code] = sender_class
        logger.info(
            f"注册发送器: {channel_code.get_channel_name(channel_code.value)} -> {sender_class.__name__}"
        )

    @classmethod
    def create_sender(
        cls, channel_code: ChannelCode, **kwargs
    ) -> Optional[ChannelSender]:
        """
        创建发送器实例

        参数：
            channel_code: 渠道代码
            **kwargs: 传递给发送器构造函数的参数

        返回：
            Optional[ChannelSender]: 发送器实例，如果未注册则返回 None
        """
        sender_class = cls._senders.get(channel_code)
        if sender_class:
            return sender_class(**kwargs)
        logger.warning(
            f"未找到渠道发送器: {channel_code.get_channel_name(channel_code.value)}"
        )
        return None

    @classmethod
    def is_registered(cls, channel_code: ChannelCode) -> bool:
        """
        检查渠道是否已注册

        参数：
            channel_code: 渠道代码

        返回：
            bool: 是否已注册
        """
        return channel_code in cls._senders
