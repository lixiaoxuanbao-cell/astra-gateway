"""
RPA 层路径文本组装器

功能：将附件的 local_path 转为可读文本，作为唯一的路径组装点
- 其他层（解析层、下载层、存储层）不做路径文本拼接
- 仅在 RPA 注入前组装一次

格式示例：
    用户消息文本

    附件：
    [图片] /path/to/image.png
    [文件] /path/to/doc.pdf
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    from src.models.routing import MessageContext

logger = logging.getLogger(__name__)

# 文件类型中文映射
FILE_TYPE_NAMES = {
    "image": "图片",
    "file": "文件",
    "video": "视频",
    "audio": "音频",
    "media": "媒体",
}


def assemble_injection_text(
    text: str,
    attachments: List[dict],
    project_root: Optional[Path] = None,
    context: Optional["MessageContext"] = None,
) -> str:
    """
    组装最终注入文本（唯一路径组装入口）

    参数：
        text: 消息文本内容
        attachments: 附件列表（字典，含 local_path / file_type / filename）
        project_root: 项目根目录（用于相对路径转绝对路径）
        context: 路由上下文 MessageContext，提供时在文本头部注入路由信息块

    返回：
        组装后的注入文本
    """
    text = (text or "").strip()
    attachment_lines = _build_attachment_lines(attachments, project_root)

    # 构建展示后缀（发送人和被回复的消息标识，帮助大模型理解当前对话流）
    suffix = ""
    if context is not None:
        sender_name = getattr(context, "sender_name", "")
        parent_id = getattr(context, "parent_id", "")

        if sender_name:
            suffix += f"发送人: {sender_name}"
            if parent_id:
                suffix += f" (这是对消息 ID: {parent_id} 的直接回复)"
            suffix += "\n"

    # 构建基础文本：用户输入在前，附件在后
    if attachment_lines:
        attachment_block = "附件：\n" + "\n".join(attachment_lines)
        body = f"{text}\n\n{attachment_block}" if text else attachment_block
    else:
        body = text

    # 若有路由上下文，拼接在用户输入后面
    if context is not None:
        try:
            context_block = context.to_injection_text()
            logger.info(
                f"assemble_injection_text: context_block=\n{context_block[:200]}"
            )
            tail = f"{suffix}{context_block}" if suffix else context_block
            return f"{body}\n\n{tail}" if body else tail
        except Exception as exc:
            logger.warning(f"assemble_injection_text: context injection failed: {exc}")

    if suffix and body:
        return f"{body}\n\n{suffix}"
    return body


def _build_attachment_lines(
    attachments: List[dict],
    project_root: Optional[Path] = None,
) -> List[str]:
    """
    构建附件路径行列表

    参数：
        attachments: 附件列表
        project_root: 项目根目录

    返回：
        格式化的附件行列表，如 ["[图片] /path/to/image.png"]
    """
    lines = []
    for att in attachments:
        local_path = att.get("local_path", "")
        file_type = att.get("file_type", "file")
        type_name = FILE_TYPE_NAMES.get(file_type, file_type)

        if not local_path:
            # 下载失败时提示，避免静默丢弃
            file_key = att.get("file_key", "unknown")
            lines.append(f"[{type_name}] 附件下载失败 (file_key: {file_key})")
            logger.warning("附件 local_path 为空，file_key=%s", file_key)
            continue

        # 相对路径与容器跨环境路径转宿主机绝对路径
        if project_root:
            if "data/attachments" in local_path:
                rel_suffix = local_path.split("data/attachments", 1)[1].lstrip("/")
                local_path = str(project_root / "data" / "attachments" / rel_suffix)
            elif not local_path.startswith("/"):
                local_path = str(project_root / local_path)

        lines.append(f"[{type_name}] {local_path} （请使用Read工具读取）")

    return lines
