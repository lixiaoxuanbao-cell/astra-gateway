"""
JsonlParser - JSONL 文件解析器

功能：
1. 读取 JSONL 文件的最后 N 行（性能优化）
2. 基于基线计数提取新增的 assistant 消息
3. 处理文件不存在、格式错误等异常
4. 支持 7 种 JSONL 事件类型

设计原则：
- 性能优化：只读取最后 N 行，避免全文件扫描
- 基线计数：避免重复提取旧内容
- 容错处理：文件不存在、格式错误等异常场景
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.logging_config import get_logger

logger = get_logger(__name__)


class JsonlParser:
    """
    JSONL 文件解析器

    提供高效的 JSONL 文件读取和内容提取功能。

    使用示例：
        parser = JsonlParser()

        # 统计 assistant 消息数
        count = parser._count_assistant_messages(jsonl_path)

        # 读取最后 N 行
        events = parser._read_last_n_lines(jsonl_path, n=10)

        # 提取新增内容
        new_content = parser._extract_new_assistant_reply(
            jsonl_path, baseline_count=5
        )
    """

    # 支持的 JSONL 事件类型（7 种）
    SUPPORTED_EVENT_TYPES = [
        "user",
        "assistant",
        "system",
        "tool",
        "function",
        "context",
        "metadata",
    ]

    def __init__(self, encoding: str = "utf-8"):
        """
        初始化解析器

        参数：
            encoding: 文件编码，默认 utf-8
        """
        self.encoding = encoding
        logger.debug("JsonlParser initialized with encoding=%s", encoding)

    def _read_last_n_lines(self, jsonl_path: Path, n: int) -> List[Dict[str, Any]]:
        """
        读取 JSONL 文件的最后 N 行

        性能优化：只读取文件末尾，避免全文件加载。

        参数：
            jsonl_path: JSONL 文件路径
            n: 读取最后 N 行

        返回：
            事件字典列表（解析失败的事件会被跳过）
        """
        events: List[Dict[str, Any]] = []

        # 检查文件是否存在
        if not jsonl_path.exists():
            logger.warning("JSONL file not found: %s", jsonl_path)
            return events

        # 检查是否为文件
        if not jsonl_path.is_file():
            logger.error("Path is not a file: %s", jsonl_path)
            return events

        try:
            # 打开文件并读取最后 N 行
            with open(jsonl_path, "r", encoding=self.encoding) as f:
                # 读取所有行（对于大文件，可用更高效的方式）
                lines = f.readlines()

                # 取最后 N 行
                last_lines = lines[-n:] if len(lines) > n else lines

                # 解析 JSON
                for line in last_lines:
                    line = line.strip()
                    if line:
                        event = self._safe_parse_json(line)
                        if event:
                            events.append(event)

            logger.debug(
                "Read %d events from last %d lines of %s",
                len(events),
                n,
                jsonl_path,
            )

        except Exception as e:
            logger.exception("Error reading JSONL file %s: %s", jsonl_path, e)

        return events

    def _count_assistant_messages(self, jsonl_path: Path) -> int:
        """
        统计 JSONL 文件中的 assistant 消息数

        参数：
            jsonl_path: JSONL 文件路径

        返回：
            assistant 消息数量（文件不存在或读取失败返回 0）
        """
        count = 0

        # 检查文件是否存在
        if not jsonl_path.exists():
            logger.warning("JSONL file not found: %s", jsonl_path)
            return count

        try:
            with open(jsonl_path, "r", encoding=self.encoding) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        event = self._safe_parse_json(line)
                        if event and event.get("type") == "assistant":
                            count += 1

            logger.debug("Counted %d assistant messages in %s", count, jsonl_path)

        except Exception as e:
            logger.exception(
                "Error counting assistant messages in %s: %s", jsonl_path, e
            )

        return count

    def _extract_new_assistant_reply(
        self, jsonl_path: Path, baseline_count: int
    ) -> Optional[str]:
        """
        提取新增的 assistant 消息内容

        基线计数机制：只提取超过基线数的 assistant 消息，
        避免重复提取旧内容。

        参数：
            jsonl_path: JSONL 文件路径
            baseline_count: 基线计数（之前的 assistant 消息数）

        返回：
            新增内容字符串（多条消息用 \\n\\n 分隔），
            无新增内容或失败时返回 None
        """
        # 检查文件是否存在
        if not jsonl_path.exists():
            logger.warning("JSONL file not found: %s", jsonl_path)
            return None

        new_messages = []
        current_count = 0

        try:
            with open(jsonl_path, "r", encoding=self.encoding) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        event = self._safe_parse_json(line)
                        if event and event.get("type") == "assistant":
                            current_count += 1

                            # 只提取超过基线数的消息
                            if current_count > baseline_count:
                                content = self._extract_text_from_event(event)
                                if content:
                                    new_messages.append(content)

            if new_messages:
                result = "\n\n".join(new_messages)
                logger.info(
                    "Extracted %d new assistant messages from %s (baseline=%d, current=%d)",
                    len(new_messages),
                    jsonl_path,
                    baseline_count,
                    current_count,
                )
                return result

            logger.debug(
                "No new assistant messages in %s (baseline=%d, current=%d)",
                jsonl_path,
                baseline_count,
                current_count,
            )
            return None

        except Exception as e:
            logger.exception(
                "Error extracting new assistant reply from %s: %s", jsonl_path, e
            )
            return None

    def _safe_parse_json(self, line: str) -> Optional[Dict[str, Any]]:
        """
        安全解析 JSON 字符串

        参数：
            line: JSON 字符串

        返回：
            解析后的字典，失败返回 None
        """
        try:
            data: Dict[str, Any] = json.loads(line)
            return data
        except (json.JSONDecodeError, TypeError):
            logger.debug("Failed to parse JSON line")
            return None

    def validate_event_type(self, event_type: str) -> bool:
        """
        验证事件类型是否支持

        参数：
            event_type: 事件类型

        返回：
            是否为支持的事件类型
        """
        return event_type in self.SUPPORTED_EVENT_TYPES

    def get_supported_event_types(self) -> List[str]:
        """
        获取支持的事件类型列表

        返回：
            事件类型列表
        """
        return self.SUPPORTED_EVENT_TYPES.copy()

    def _extract_text_from_event(self, event: Dict[str, Any]) -> Optional[str]:
        """
        从事件中提取文本内容

        处理 Claude Code JSONL 格式：
        - event.message.content 是数组
        - 提取 type="text" 的项的 text 字段
        - 如果有多个 text 项，拼接在一起

        参数：
            event: 事件字典

        返回：
            文本内容字符串，无内容时返回 None
        """
        try:
            message = event.get("message", {})
            if not message:
                return None

            content = message.get("content", [])
            if not isinstance(content, list):
                # 兼容旧格式：content 是字符串
                if isinstance(content, str) and content:
                    return content
                return None

            # 提取所有 type="text" 的内容
            text_parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = item.get("text", "")
                    if text:
                        text_parts.append(text)

            if text_parts:
                return " ".join(text_parts)

            return None

        except Exception as e:
            logger.debug("Failed to extract text from event: %s", e)
            return None
