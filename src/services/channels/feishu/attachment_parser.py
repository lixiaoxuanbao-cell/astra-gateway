"""
飞书附件解析器（统一实现）

将飞书消息中的附件信息解析为统一的 Attachment 对象。
所有飞书相关模块应使用此模块进行附件解析，避免重复实现。

飞书 API 实际字段对照：
- image 消息: content 中有 image_key
- file 消息: content 中有 file_key + file_name
- audio 消息: content 中有 file_key + duration（不是 audio_key）
- media/video 消息: content 中有 file_key + 可选 image_key（不是 video_key）
"""

import logging
from typing import Any, Dict, List, Optional

from src.services.channels.base.channel_adapter import Attachment

logger = logging.getLogger(__name__)

# 附件类型的 key 集合，用于快速判断消息是否包含附件
ATTACHMENT_KEYS = frozenset({"image_key", "file_key"})

# 已知的附件消息类型
ATTACHMENT_MSG_TYPES = frozenset({"image", "file", "audio", "media"})


def parse_attachments(
    content_dict: Dict[str, Any],
    msg_type: str,
    message_id: str,
    chat_id: str,
) -> List[Attachment]:
    """
    解析飞书消息中的附件

    根据 msg_type 精确匹配飞书 API 的字段规则，返回不可变的 Attachment 列表。
    纯函数，不修改传入参数。

    参数：
        content_dict: 消息内容字典（已解析的 JSON）
        msg_type: 飞书消息类型（image/file/audio/media/text 等）
        message_id: 消息 ID，用于生成默认文件名
        chat_id: 聊天 ID（保留参数，供后续扩展使用）

    返回：
        List[Attachment]: 附件列表（可能为空）
    """
    # 根据消息类型精确解析
    parser = _TYPE_PARSERS.get(msg_type)
    if parser is not None:
        result = parser(content_dict, message_id)
        if result is not None:
            return [result]

    # 兜底：未知消息类型时，尝试从通用字段中提取
    return _parse_fallback(content_dict, message_id)


def has_attachment_keys(content_dict: Dict[str, Any]) -> bool:
    """
    快速判断消息内容中是否可能包含附件

    用于在解析前做轻量级预检查，避免不必要的解析开销。

    参数：
        content_dict: 消息内容字典

    返回：
        bool: 是否包含附件相关的 key
    """
    return bool(ATTACHMENT_KEYS & content_dict.keys())


def _parse_image(content_dict: Dict[str, Any], message_id: str) -> Optional[Attachment]:
    """解析图片消息：image_key -> file_type=image"""
    image_key = content_dict.get("image_key")
    if not image_key:
        return None
    return Attachment(
        file_key=image_key,
        file_type="image",
        filename=f"image_{message_id}.png",
    )


def _parse_file(content_dict: Dict[str, Any], message_id: str) -> Optional[Attachment]:
    """解析文件消息：file_key + file_name -> file_type=file"""
    file_key = content_dict.get("file_key")
    if not file_key:
        return None
    return Attachment(
        file_key=file_key,
        file_type="file",
        filename=content_dict.get("file_name", f"file_{message_id}"),
    )


def _parse_audio(content_dict: Dict[str, Any], message_id: str) -> Optional[Attachment]:
    """解析音频消息：file_key + duration -> file_type=audio"""
    file_key = content_dict.get("file_key")
    if not file_key:
        return None
    return Attachment(
        file_key=file_key,
        file_type="audio",
        filename=f"audio_{message_id}.mp3",
    )


def _parse_media(content_dict: Dict[str, Any], message_id: str) -> Optional[Attachment]:
    """解析视频/媒体消息：file_key + 可选 image_key -> file_type=video"""
    file_key = content_dict.get("file_key")
    if not file_key:
        return None
    return Attachment(
        file_key=file_key,
        file_type="video",
        filename=f"video_{message_id}.mp4",
    )


def _parse_fallback(content_dict: Dict[str, Any], message_id: str) -> List[Attachment]:
    """
    兜底解析：当 msg_type 不在已知类型中时，按字段存在性推断

    优先级：image_key > file_key
    """
    attachments: List[Attachment] = []

    image_key = content_dict.get("image_key")
    if image_key:
        attachments.append(
            Attachment(
                file_key=image_key,
                file_type="image",
                filename=f"image_{message_id}.png",
            )
        )

    # 仅在没有 image_key 时才用 file_key 兜底，避免 media 类型重复
    file_key = content_dict.get("file_key")
    if file_key and not image_key:
        attachments.append(
            Attachment(
                file_key=file_key,
                file_type="file",
                filename=content_dict.get("file_name", f"file_{message_id}"),
            )
        )

    return attachments


# 消息类型 -> 解析函数映射
_TYPE_PARSERS = {
    "image": _parse_image,
    "file": _parse_file,
    "audio": _parse_audio,
    "media": _parse_media,
}
