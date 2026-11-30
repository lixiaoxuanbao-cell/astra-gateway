"""渠道基类模块"""

from .channel_adapter import (
    Attachment,
    ChannelReceiver,
    UnifiedMessage,
)
from .channel_sender import (
    ChannelSender,
    ChannelStatus,
    MessageType,
    SendMessage,
    SendResult,
    SendStatus,
)

__all__ = [
    # 接收器
    "ChannelReceiver",
    "UnifiedMessage",
    "Attachment",
    # 发送器
    "ChannelSender",
    "SendResult",
    "SendMessage",
    "MessageType",
    "SendStatus",
    "ChannelStatus",
]
