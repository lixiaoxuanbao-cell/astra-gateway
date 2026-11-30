"""
心跳检测器

功能：从 Claude Code JSONL 事件流中检测 AI 执行状态，
实现五级检测逻辑以判断会话是否完成或需要强制中止。

五级检测逻辑：
- L1: turn_duration 持续更新 → is_alive=True
- L2: progress 事件出现 → is_alive=True
- L3: stop_reason 出现 → is_completed=True
- L4: 心跳静默 > 8s → is_completed=True（降低延迟）
- L5: 心跳静默 > 300s → should_abort=True

设计原则：
- 纯函数式检测，不持有状态
- 不可变数据类返回结果
- 线程安全（无共享状态）
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HeartbeatStatus:
    """
    心跳检测状态数据类（不可变）

    属性：
        is_alive: AI 正在运行（有活跃心跳）
        is_completed: 已完成（可安全提取结果）
        should_abort: 应强制退出（超时或异常）

    优先级：should_abort > is_completed > is_alive
    即 should_abort=True 时，其他标志位意义不大
    """

    is_alive: bool = False
    is_completed: bool = False
    should_abort: bool = False


class HeartbeatDetector:
    """
    心跳检测器

    通过分析 JSONL 事件流判断 AI 执行状态。
    无状态设计，每次 detect() 调用独立。

    使用示例：
        detector = HeartbeatDetector(
            heartbeat_timeout=8,
            force_timeout=300
        )

        # 持续轮询检测
        while True:
            events = read_last_events(jsonl_path, last_n=10)
            status = detector.detect(events)

            if status.should_abort:
                logger.error("Session timeout, force abort")
                break
            elif status.is_completed:
                logger.info("Session completed successfully")
                break
            elif status.is_alive:
                logger.debug("AI is still running")

            time.sleep(2)
    """

    def __init__(self, heartbeat_timeout: int = 8, force_timeout: int = 300):
        """
        初始化检测器

        参数：
            heartbeat_timeout: 心跳超时阈值（秒），默认 8 秒
                              超过此时无心跳则标记为 is_completed
            force_timeout: 强制超时阈值（秒），默认 300 秒（5分钟）
                           超过此时无心跳则标记为 should_abort

        约束：
            - force_timeout 必须 > heartbeat_timeout
            - 两个超时值必须为正整数
        """
        if force_timeout <= heartbeat_timeout:
            raise ValueError(
                f"force_timeout ({force_timeout}) must be greater than "
                f"heartbeat_timeout ({heartbeat_timeout})"
            )

        if heartbeat_timeout <= 0 or force_timeout <= 0:
            raise ValueError(
                f"Timeout values must be positive: "
                f"heartbeat_timeout={heartbeat_timeout}, "
                f"force_timeout={force_timeout}"
            )

        self.heartbeat_timeout = heartbeat_timeout
        self.force_timeout = force_timeout

        logger.debug(
            "HeartbeatDetector initialized: "
            f"heartbeat_timeout={heartbeat_timeout}s, "
            f"force_timeout={force_timeout}s"
        )

    def detect(self, events: List[dict]) -> HeartbeatStatus:
        """
        检测事件流的心跳状态

        参数：
            events: JSONL 文件中最近的 N 行事件（已解析为字典列表）
                    通常取最后 10-20 行即可，不必读取整个文件

        返回：
            HeartbeatStatus 不可变实例

        检测逻辑：
            1. L3 优先检测：是否有 stop_reason → is_completed=True
            2. L5 超时检测：最后心跳时间距现在 > force_timeout → should_abort=True
            3. L4 超时检测：最后心跳时间距现在 > heartbeat_timeout 且最后事件是 assistant → is_completed=True
            4. L1 活跃检测：turn_duration 存在且在更新 → is_alive=True
            5. L2 活跃检测：progress 事件存在 → is_alive=True

        注意：
            - 事件必须包含 timestamp 字段（ISO 8601 格式）
            - 时间比较使用 UTC 时区
            - 无事件时返回默认状态（所有标志 False）
            - L4 检测要求最后一条事件是 assistant 类型（避免AI未开始回复就超时）
        """
        if not events:
            logger.debug("No events provided, returning default status")
            return HeartbeatStatus()

        now = datetime.now(timezone.utc)
        last_heartbeat_time: Optional[datetime] = None
        has_turn_duration = False
        has_progress = False
        has_assistant_in_last_events = False  # 最后几条事件中是否有 assistant

        for event in events:
            # --- L3: stop_reason 检测 ---
            if event.get("stop_reason") is not None:
                logger.debug("L3 detected: stop_reason=%s", event.get("stop_reason"))
                # 找到 stop_reason 即可返回，无需继续检测
                return HeartbeatStatus(
                    is_alive=False, is_completed=True, should_abort=False
                )

            # --- 提取事件时间戳 ---
            event_time = self._parse_event_time(event)
            if event_time is None:
                continue

            # 更新最后心跳时间和事件类型
            if last_heartbeat_time is None or event_time > last_heartbeat_time:
                last_heartbeat_time = event_time
                event.get("type")

            # --- L1: turn_duration 检测 ---
            if event.get("turn_duration") is not None:
                has_turn_duration = True
                logger.debug("L1 detected: turn_duration present")

            # --- L2: progress 检测 ---
            if event.get("type") == "progress":
                has_progress = True
                logger.debug("L2 detected: progress event")

            # --- 检测是否有 assistant 事件（用于 L4 判断）---
            if event.get("type") == "assistant":
                has_assistant_in_last_events = True

        # --- 无有效心跳事件 ---
        if last_heartbeat_time is None:
            logger.debug("No valid heartbeat events found")
            return HeartbeatStatus()

        # 计算静默时长
        silence_seconds = (now - last_heartbeat_time).total_seconds()
        logger.debug(
            "Heartbeat silence: %.1fs (last event at %s)",
            silence_seconds,
            last_heartbeat_time.isoformat(),
        )

        # --- L5: 强制超时检测 ---
        if silence_seconds > self.force_timeout:
            logger.warning(
                "L5 detected: silence %.1fs > force_timeout %ds",
                silence_seconds,
                self.force_timeout,
            )
            return HeartbeatStatus(
                is_alive=False, is_completed=False, should_abort=True
            )

        # --- L4: 心跳超时检测 ---
        # 只有当最近几条事件中有 assistant 类型时才认为完成
        # 避免 AI 还未开始回复就因静默而触发完成
        if silence_seconds > self.heartbeat_timeout:
            if has_assistant_in_last_events:
                logger.info(
                    "L4 detected: silence %.1fs > heartbeat_timeout %ds, has_assistant=True",
                    silence_seconds,
                    self.heartbeat_timeout,
                )
                return HeartbeatStatus(
                    is_alive=False, is_completed=True, should_abort=False
                )
            else:
                logger.debug(
                    "L4 timeout reached but no assistant events in recent history, continuing to wait"
                )
                # 继续等待，不返回完成状态

        # --- L1 & L2: 活跃检测 ---
        is_alive = has_turn_duration or has_progress

        logger.debug(
            "Final status: is_alive=%s (turn_duration=%s, progress=%s)",
            is_alive,
            has_turn_duration,
            has_progress,
        )

        return HeartbeatStatus(
            is_alive=is_alive, is_completed=False, should_abort=False
        )

    def _parse_event_time(self, event: dict) -> Optional[datetime]:
        """
        从事件中解析时间戳

        支持 Claude Code JSONL 格式：
        - timestamp 字段（ISO 8601 字符串）
        - created_at 字段（备选）

        参数：
            event: 单个事件字典

        返回：
            datetime 对象（UTC 时区）或 None（解析失败）
        """
        # 优先使用 timestamp 字段
        timestamp_str = event.get("timestamp")

        # 备选：created_at 字段
        if timestamp_str is None:
            timestamp_str = event.get("created_at")

        if timestamp_str is None:
            return None

        # 解析 ISO 8601 格式
        try:
            if isinstance(timestamp_str, (int, float)):
                # Unix 时间戳（秒）
                return datetime.fromtimestamp(timestamp_str, tz=timezone.utc)

            # ISO 8601 字符串
            return datetime.fromisoformat(timestamp_str.replace("Z", "+00:00"))
        except (ValueError, TypeError) as e:
            logger.debug("Failed to parse timestamp '%s': %s", timestamp_str, e)
            return None
