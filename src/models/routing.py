"""
路由上下文模型

封装消息路由所需的元数据，用于 RPA 注入和 MCP 返回。
"""

from dataclasses import dataclass, fields
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class MessageContext:
    """消息路由上下文

    封装消息的来源和路由信息，确保 RPA 回复时能精准送达。
    """

    # 核心路由
    chat_id: str
    bot_id: str
    channel_code: int
    chat_type: Optional[str] = None  # p2p / group，必须从报文中提取

    # 发送者信息
    sender_id: Optional[str] = ""
    sender_name: Optional[str] = ""

    # 追溯信息
    thread_id: Optional[str] = ""
    message_id: Optional[str] = ""
    parent_id: Optional[str] = ""

    # 绑定信息
    consumer_id: Optional[str] = ""
    session_id: Optional[str] = ""

    def to_injection_text(self) -> str:
        """生成注入 RPA 的文本上下文块"""
        lines = [
            "【消息路由上下文 — 回复时必须使用以下参数】",
            f"bot_id: {self.bot_id}",
            f"channel_code: {self.channel_code}",
            f"chat_id: {self.chat_id}",
            f"chat_type: {self.chat_type or ''}",
            f"sender_id: {self.sender_id or ''}",
            f"sender_name: {self.sender_name or ''}",
            f"parent_id: {self.parent_id or ''}",
            f"session_id: {self.session_id or ''}",
            "【路由上下文结束】",
        ]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        """转换为字典"""
        return {
            "chat_id": self.chat_id,
            "bot_id": self.bot_id,
            "channel_code": self.channel_code,
            "chat_type": self.chat_type,
            "sender_id": self.sender_id,
            "sender_name": self.sender_name,
            "thread_id": self.thread_id,
            "message_id": self.message_id,
            "parent_id": self.parent_id,
            "consumer_id": self.consumer_id,
            "session_id": self.session_id,
        }


# 内容字段：合并时按组内所有消息聚合，取值语义与路由字段不同
MERGED_CONTENT_FIELDS = frozenset(
    {"text", "requires_tool_mode", "has_attachments", "attachments"}
)


@dataclass(frozen=True)
class RoutedMessage:
    """RPA 层消息统一 schema（字段唯一来源）

    链路：DB 出队（base_rpa / cli_worker）→ 窗口合并（message_merger）
    → 注入（base_rpa）。任何一跳不得静默丢弃本类声明的字段；
    契约测试（tests/test_message_merger.py）逐一断言。

    路由字段（bot_id / chat_type / sender_id / session_id / parent_id 等）
    在合并时取组内最新一条的值透传 —— 按 chat_id 分组的前提即同会话同 bot。
    """

    # 标识与路由（合并时取 latest 透传）
    # 标识字段给空串默认值：脏数据不炸合并器轮询，交由 base_rpa 防御层显式报错
    message_id: str = ""
    chat_id: str = ""
    bot_id: str = ""
    chat_type: Optional[str] = None
    sender_id: Optional[str] = None
    session_id: Optional[str] = None
    parent_id: Optional[str] = None

    # 内容（合并时聚合）
    type: Optional[str] = None
    text: str = ""
    requires_tool_mode: bool = False
    timestamp: Optional[Any] = None  # datetime，DB 出队时为 created_at
    has_attachments: bool = False
    attachments: tuple = ()  # 不可变化，与全局 immutability 规则一致

    @classmethod
    def field_names(cls) -> frozenset:
        """全部字段名（契约测试与合并器共用）"""
        return frozenset(f.name for f in fields(cls))

    @classmethod
    def from_message_dict(cls, d: Dict[str, Any]) -> "RoutedMessage":
        """从出队 dict 构建；缺字段时容忍（默认值），未知字段忽略"""
        known = cls.field_names()
        kwargs = {k: v for k, v in d.items() if k in known}
        atts = kwargs.get("attachments")
        if isinstance(atts, list):
            kwargs["attachments"] = tuple(atts)
        return cls(**kwargs)

    def to_message_dict(self) -> Dict[str, Any]:
        """还原为出队 dict 形态（attachments 还原为 list）"""
        d = {k: getattr(self, k) for k in self.field_names()}
        if isinstance(d.get("attachments"), tuple):
            d["attachments"] = list(d["attachments"])
        return d
