"""
RPA 层消息合并器

功能：在 RPA 处理层实现可配置窗口期消息合并
- 同一个 chat_id 在窗口期内的消息合并为一条
- 文本按时间顺序拼接（换行分隔）
- 附件列表合并
- 使用最新消息的 message_id 作为合并后标识

设计原则：
- 纯函数，不可变模式
- 不持有状态，每次调用独立
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from src.models.routing import RoutedMessage

logger = logging.getLogger(__name__)

# 合并窗口时长（秒），可通过环境变量覆盖
MERGE_WINDOW_SECONDS = int(os.environ.get("RPA_MERGE_WINDOW_SECONDS", "10"))


def merge_messages_by_window(
    messages: List[dict],
    window_seconds: int = MERGE_WINDOW_SECONDS,
) -> List[dict]:
    """
    按 chat_id 分组，窗口期合并消息

    规则：
    1. 按 chat_id 分组
    2. 每组检查最新消息的 timestamp，距现在 < window_seconds 则暂不处理
    3. 窗口关闭后，合并同组消息为一条

    参数：
        messages: 未处理消息列表（字典格式）
        window_seconds: 合并窗口时长（秒）

    返回：
        合并后的消息列表（仅包含窗口已关闭的组）
    """
    if not messages:
        return []

    groups = _group_by_chat_id(messages)
    now = datetime.now()
    result = []

    for chat_id, group_msgs in groups.items():
        if not _is_window_closed(group_msgs, now, window_seconds):
            logger.debug(
                "chat_id=%s 窗口未关闭，暂不处理 (%d 条消息)",
                chat_id[:12] if chat_id else "unknown",
                len(group_msgs),
            )
            continue

        # 单条消息无需合并
        if len(group_msgs) == 1:
            result.append(group_msgs[0])
        else:
            merged = _merge_group(group_msgs)
            result.append(merged)
            logger.info(
                "合并消息: chat_id=%s, %d 条 -> 1 条",
                chat_id[:12] if chat_id else "unknown",
                len(group_msgs),
            )

    return result


def _group_by_chat_id(messages: List[dict]) -> Dict[str, List[dict]]:
    """按 chat_id 分组，保持原始时间顺序"""
    groups: Dict[str, List[dict]] = {}
    for msg in messages:
        chat_id = msg.get("chat_id", "")
        if chat_id not in groups:
            groups[chat_id] = []
        groups[chat_id].append(msg)
    return groups


def _is_window_closed(
    group_msgs: List[dict],
    now: datetime,
    window_seconds: int,
) -> bool:
    """检查消息组的合并窗口是否已关闭"""
    latest_ts = _get_latest_timestamp(group_msgs)
    if latest_ts is None:
        # 无时间戳信息，视为窗口已关闭
        return True

    deadline = latest_ts + timedelta(seconds=window_seconds)
    return now >= deadline


def _get_latest_timestamp(messages: List[dict]) -> Optional[datetime]:
    """获取消息组中最新的时间戳"""
    latest = None
    for msg in messages:
        ts = msg.get("timestamp")
        if ts is None:
            continue
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except ValueError:
                continue
        if latest is None or ts > latest:
            latest = ts
    return latest


def _merge_group(messages: List[dict]) -> dict:
    """
    合并同一 chat_id 的消息组

    合并规则：
    - 文本按时间顺序拼接（换行分隔）
    - 附件列表合并
    - 路由字段（bot_id/chat_type/sender_id/session_id/parent_id 等）
      取组内最新一条的值透传 —— 按 chat_id 分组的前提即同会话同 bot。
      字段清单以 RoutedMessage 为唯一来源，禁止白名单重建导致丢字段
      （2026-08-24 故障：丢 bot_id 导致误开新终端、丢 chat_type 导致回复无法路由）
    - 保留所有原始 message_id 用于批量标记已处理
    """
    sorted_msgs = sorted(
        messages,
        key=lambda m: m.get("timestamp") or datetime.min,
    )

    # 收集非空文本
    texts = [
        m.get("text", "").strip() for m in sorted_msgs if m.get("text", "").strip()
    ]
    merged_text = "\n".join(texts)

    # 合并附件列表
    merged_attachments = []
    has_any_attachments = False
    for m in sorted_msgs:
        atts = m.get("attachments", [])
        if atts:
            merged_attachments.extend(atts)
            has_any_attachments = True
        if m.get("has_attachments"):
            has_any_attachments = True

    latest = sorted_msgs[-1]

    # 收集所有原始 message_id
    all_ids = [m.get("message_id") for m in sorted_msgs if m.get("message_id")]

    # 路由字段经 RoutedMessage 收口透传（取 latest），内容字段按合并语义覆盖
    routed = RoutedMessage.from_message_dict(latest)
    merged = routed.to_message_dict()
    merged.update(
        {
            "text": merged_text,
            "requires_tool_mode": any(m.get("requires_tool_mode") for m in sorted_msgs),
            "has_attachments": has_any_attachments,
            "attachments": merged_attachments,
            # 合并元数据
            "merged_message_ids": all_ids,
            "is_merged": len(sorted_msgs) > 1,
        }
    )
    return merged
