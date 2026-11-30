"""
渠道适配器基类模块

定义所有渠道接收器的统一接口和数据结构。

设计原则：
1. 使用抽象基类确保所有渠道实现一致的接口
2. 统一消息格式，便于后续处理和路由
3. 类型安全，使用完整的类型注解
4. 不可变数据结构，避免意外修改

使用示例：
    from src.services.channels.base.channel_adapter import (
        ChannelReceiver,
        UnifiedMessage,
        Attachment
    )
    from src.core.channels import ChannelCode

    class FeishuReceiver(ChannelReceiver):
        channel_code = ChannelCode.FEISHU

        def start(self):
            # 实现启动逻辑
            pass

        def parse_message(self, raw_data: dict) -> UnifiedMessage:
            # 实现消息解析逻辑
            pass
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

# 导入渠道代码枚举
from src.core.channels import ChannelCode

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Attachment:
    """
    附件数据类（不可变）

    表示消息中的附件信息，如文件、图片、视频等。

    属性：
        file_key: 文件唯一标识符（在平台内部的 key）
        file_type: 文件类型（image/file/audio/video 等）
        filename: 原始文件名
        download_url: 可选的下载 URL
        size: 可选的文件大小（字节）
        mime_type: 可选的 MIME 类型
        local_path: 可选的本地存储路径（下载后填充）

    不可变性：使用 frozen=True 确保创建后无法修改
    """

    file_key: str
    file_type: str
    filename: str
    download_url: Optional[str] = None
    size: Optional[int] = None
    mime_type: Optional[str] = None
    local_path: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "file_key": self.file_key,
            "file_type": self.file_type,
            "filename": self.filename,
            "download_url": self.download_url,
            "size": self.size,
            "mime_type": self.mime_type,
            "local_path": self.local_path,
        }


@dataclass(frozen=True)
class UnifiedMessage:
    """
    统一消息格式（不可变）

    所有渠道的消息都将转换为这种统一格式，便于后续处理。

    属性：
        message_id: 消息唯一标识符
        channel_code: 渠道代码（ChannelCode 枚举的值）
        sender_id: 发送者 ID
        content: 消息文本内容
        message_type: 消息类型（text/post/card/image/file 等）
        timestamp: 消息时间戳
        attachments: 附件列表
        mentions: @mention 列表，格式为 [{"user_id": "ou_xxx", "name": "张三"}]
        raw_data: 原始平台数据（用于调试和扩展）

    不可变性：使用 frozen=True 确保创建后无法修改
    """

    message_id: str
    channel_code: int  # ChannelCode 枚举的值
    sender_id: str
    content: str
    message_type: str
    timestamp: datetime
    attachments: List[Attachment] = field(default_factory=list)
    mentions: List[Dict[str, str]] = field(default_factory=list)
    raw_data: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        """初始化后验证"""
        # 验证 channel_code 是否有效
        if not ChannelCode.is_valid(self.channel_code):
            logger.warning(
                f"无效的渠道代码: {self.channel_code}, "
                f"message_id: {self.message_id}"
            )

        # 验证必需字段
        if not self.message_id:
            raise ValueError("message_id 不能为空")
        if not self.sender_id:
            raise ValueError("sender_id 不能为空")

    def get_channel_name(self) -> Optional[str]:
        """获取渠道名称"""
        return ChannelCode.get_channel_name(self.channel_code)

    def get_channel_display_name(self) -> str:
        """获取渠道显示名称"""
        try:
            return ChannelCode(self.channel_code).get_display_name()
        except ValueError:
            return f"Unknown({self.channel_code})"

    def get_channel_emoji(self) -> str:
        """获取渠道 Emoji"""
        try:
            return ChannelCode(self.channel_code).get_emoji()
        except ValueError:
            return "❓"

    def has_attachments(self) -> bool:
        """检查是否有附件"""
        return len(self.attachments) > 0

    def get_attachments_by_type(self, file_type: str) -> List[Attachment]:
        """按类型获取附件"""
        return [a for a in self.attachments if a.file_type == file_type]

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式（用于序列化）"""
        return {
            "message_id": self.message_id,
            "channel_code": self.channel_code,
            "channel_name": self.get_channel_name(),
            "sender_id": self.sender_id,
            "content": self.content,
            "message_type": self.message_type,
            "timestamp": self.timestamp.isoformat(),
            "attachments": [a.to_dict() for a in self.attachments],
            # raw_data 通常不序列化，包含敏感信息
        }

    def to_log_str(self) -> str:
        """生成日志字符串（精简版）"""
        channel_emoji = self.get_channel_emoji()
        content_preview = (
            self.content[:50] + "..." if len(self.content) > 50 else self.content
        )
        attachment_info = (
            f"+{len(self.attachments)}附件" if self.has_attachments() else ""
        )
        return (
            f"{channel_emoji} [{self.get_channel_display_name()}] "
            f"消息:{self.message_id} | "
            f"发送者:{self.sender_id} | "
            f"类型:{self.message_type}{attachment_info} | "
            f"内容:{content_preview}"
        )


class ChannelReceiver(ABC):
    """
    渠道接收器抽象基类

    所有渠道的接收器必须继承此类并实现所有抽象方法。

    设计模式：适配器模式
    - 将各平台不同的消息格式适配为统一的 UnifiedMessage
    - 提供统一的接口供上层调用

    使用方式：
        1. 继承 ChannelReceiver
        2. 设置 channel_code 类属性
        3. 实现所有抽象方法
        4. 可选：重写健康检查相关方法
    """

    # 子类必须设置此属性
    channel_code: ChannelCode

    @abstractmethod
    def start(self) -> None:
        """
        启动接收服务

        子类必须实现此方法，用于启动渠道的消息接收服务。

        可能的操作：
        - 启动 Webhook 服务器
        - 建立 WebSocket 连接
        - 启动轮询服务

        抛出：
            Exception: 启动失败时抛出异常
        """

    @abstractmethod
    def stop(self) -> None:
        """
        停止接收服务

        子类必须实现此方法，用于优雅地停止接收服务。

        注意事项：
        - 应等待已接收的消息处理完成
        - 释放所有资源（连接、线程等）
        - 确保不会有残留消息丢失
        """

    @abstractmethod
    def parse_message(self, raw_data: Dict[str, Any]) -> UnifiedMessage:
        """
        解析消息为统一格式

        子类必须实现此方法，将平台特定的消息格式转换为 UnifiedMessage。

        参数：
            raw_data: 平台原始消息数据

        返回：
            UnifiedMessage: 统一格式的消息对象

        抛出：
            ValueError: 消息格式无效或缺少必需字段
            KeyError: 缺少必需的字段

        注意事项：
            - 应捕获平台特定的异常并转换为标准异常
            - 应验证必需字段的存在
            - 应记录解析失败的详细信息
        """

    @abstractmethod
    def extract_session_id(self, message: UnifiedMessage) -> str:
        """
        提取标准化 SessionID

        子类必须实现此方法，根据渠道特征（如 chat_id、sender_id）
        生成跨平台、跨进程识别对话的唯一会话标识。

        参数:
            message: 统一消息对象

        返回:
            str: SessionID
        """

    def health_check(self) -> bool:
        """
        健康检查

        检查接收服务是否正常运行。子类可以重写此方法实现自定义检查。

        默认实现：返回 True（假设服务正常）

        可能的检查项：
        - Webhook 服务器是否运行
        - WebSocket 连接是否活跃
        - 配置是否有效
        - 凭证是否过期

        返回：
            bool: True 表示健康，False 表示不健康
        """
        return True

    def get_health_status(self) -> Dict[str, Any]:
        """
        获取详细健康状态

        子类可以重写此方法提供更详细的健康信息。

        返回：
            Dict[str, Any]: 健康状态信息字典
                - healthy: bool - 是否健康
                - status: str - 状态描述
                - details: dict - 详细信息（可选）
        """
        return {
            "healthy": self.health_check(),
            "status": "running" if self.health_check() else "unhealthy",
            "channel_code": self.channel_code.value,
            "channel_name": self.channel_code.get_channel_name(self.channel_code.value),
        }

    def validate_message(self, message: UnifiedMessage) -> bool:
        """
        验证消息有效性

        在消息解析后进行额外验证。子类可以重写此方法添加特定验证逻辑。

        参数：
            message: 待验证的消息对象

        返回：
            bool: True 表示有效，False 表示无效
        """
        # 基本验证已在 UnifiedMessage.__post_init__ 中完成
        # 这里可以添加业务逻辑验证
        return True

    def handle_receive_error(self, error: Exception, raw_data: Dict[str, Any]) -> None:
        """
        处理接收错误

        子类可以重写此方法实现自定义错误处理。

        参数：
            error: 发生的异常
            raw_data: 原始消息数据

        默认行为：记录错误日志
        """
        logger.error(
            f"接收消息时发生错误 - 渠道:{self.channel_code.get_channel_name(self.channel_code.value)}, "
            f"错误类型:{type(error).__name__}, "
            f"错误信息:{str(error)}"
        )

    def get_supported_message_types(self) -> List[str]:
        """
        获取支持的消息类型

        子类可以重写此方法声明支持的消息类型。

        返回：
            List[str]: 支持的消息类型列表
        """
        return ["text"]


class ChannelReceiverFactory:
    """
    渠道接收器工厂（可选）

    用于创建和管理渠道接收器实例。

    使用示例：
        factory = ChannelReceiverFactory()
        feishu_receiver = factory.create_receiver(ChannelCode.FEISHU, config={...})
    """

    _receivers: Dict[ChannelCode, type] = {}

    @classmethod
    def register(cls, channel_code: ChannelCode, receiver_class: type) -> None:
        """
        注册接收器类

        参数：
            channel_code: 渠道代码
            receiver_class: 接收器类（必须继承 ChannelReceiver）
        """
        if not issubclass(receiver_class, ChannelReceiver):
            raise TypeError(f"{receiver_class} 必须继承 ChannelReceiver")

        cls._receivers[channel_code] = receiver_class
        logger.info(
            f"注册接收器: {channel_code.get_channel_name(channel_code.value)} -> {receiver_class.__name__}"
        )

    @classmethod
    def create_receiver(
        cls, channel_code: ChannelCode, **kwargs
    ) -> Optional[ChannelReceiver]:
        """
        创建接收器实例

        参数：
            channel_code: 渠道代码
            **kwargs: 传递给接收器构造函数的参数

        返回：
            Optional[ChannelReceiver]: 接收器实例，如果未注册则返回 None
        """
        receiver_class = cls._receivers.get(channel_code)
        if receiver_class:
            return receiver_class(**kwargs)
        logger.warning(
            f"未找到渠道接收器: {channel_code.get_channel_name(channel_code.value)}"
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
        return channel_code in cls._receivers
