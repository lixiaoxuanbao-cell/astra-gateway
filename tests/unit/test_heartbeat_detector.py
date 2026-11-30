"""
Unit tests for HeartbeatDetector

测试五级检测逻辑：
- L1: turn_duration 持续更新 → is_alive=True
- L2: progress 事件出现 → is_alive=True
- L3: stop_reason 出现 → is_completed=True
- L4: 心跳静默 > 30s → is_completed=True
- L5: 心跳静默 > 300s → should_abort=True
"""

from datetime import datetime, timedelta, timezone

import pytest

from src.processors.heartbeat_detector import HeartbeatDetector


class TestHeartbeatDetector:
    """测试心跳检测器核心功能"""

    def test_init_with_valid_timeouts(self):
        """测试有效超时参数初始化"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        assert detector.heartbeat_timeout == 30
        assert detector.force_timeout == 300

    def test_init_force_timeout_not_greater(self):
        """测试 force_timeout 必须 > heartbeat_timeout"""
        with pytest.raises(ValueError, match="force_timeout.*must be greater than"):
            HeartbeatDetector(heartbeat_timeout=300, force_timeout=30)

    def test_init_negative_timeout(self):
        """测试负超时值应报错"""
        with pytest.raises(ValueError, match="Timeout values must be positive"):
            HeartbeatDetector(heartbeat_timeout=-10, force_timeout=300)

    def test_init_zero_timeout(self):
        """测试零超时值应报错"""
        with pytest.raises(ValueError, match="Timeout values must be positive"):
            HeartbeatDetector(heartbeat_timeout=0, force_timeout=300)


class TestL3StopReasonDetection:
    """测试 L3 级检测：stop_reason 出现"""

    def test_stop_reason_end_turn(self):
        """检测 stop_reason=end_turn → is_completed=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {"timestamp": now.isoformat(), "type": "message", "role": "assistant"},
            {
                "timestamp": (now + timedelta(seconds=1)).isoformat(),
                "stop_reason": "end_turn",
            },
        ]

        status = detector.detect(events)

        assert status.is_completed is True
        assert status.is_alive is False
        assert status.should_abort is False

    def test_stop_reason_max_tokens(self):
        """检测 stop_reason=max_tokens → is_completed=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [{"timestamp": now.isoformat(), "stop_reason": "max_tokens"}]

        status = detector.detect(events)

        assert status.is_completed is True

    def test_stop_reason_interrupted(self):
        """检测 stop_reason=interrupted → is_completed=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [{"timestamp": now.isoformat(), "stop_reason": "interrupted"}]

        status = detector.detect(events)

        assert status.is_completed is True


class TestL5ForceTimeoutDetection:
    """测试 L5 级检测：强制超时 > 300s"""

    def test_force_timeout_exceeded(self):
        """静默 > force_timeout → should_abort=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        # 最后事件在 301 秒前
        events = [
            {
                "timestamp": (now - timedelta(seconds=301)).isoformat(),
                "type": "message",
                "role": "assistant",
            }
        ]

        status = detector.detect(events)

        assert status.should_abort is True
        assert status.is_completed is False
        assert status.is_alive is False

    def test_force_timeout_boundary(self):
        """静默 = force_timeout + 1 → should_abort=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=301)).isoformat(),
                "type": "progress",
            }
        ]

        status = detector.detect(events)

        assert status.should_abort is True


class TestL4HeartbeatTimeoutDetection:
    """测试 L4 级检测：心跳超时 > 30s"""

    def test_heartbeat_timeout_exceeded(self):
        """静默 > heartbeat_timeout 且有 assistant 事件 → is_completed=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=31)).isoformat(),
                "type": "assistant",  # 必须是 assistant 类型才触发 L4
                "role": "assistant",
            }
        ]

        status = detector.detect(events)

        assert status.is_completed is True
        assert status.should_abort is False
        assert status.is_alive is False

    def test_heartbeat_timeout_boundary(self):
        """静默 = heartbeat_timeout + 1 且有 assistant 事件 → is_completed=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=31)).isoformat(),
                "type": "assistant",  # 必须是 assistant 类型才触发 L4
            }
        ]

        status = detector.detect(events)

        assert status.is_completed is True


class TestL1TurnDurationDetection:
    """测试 L1 级检测：turn_duration 存在"""

    def test_turn_duration_present(self):
        """turn_duration 存在 → is_alive=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": now.isoformat(),
                "type": "message",
                "role": "assistant",
                "turn_duration": 2.5,
            }
        ]

        status = detector.detect(events)

        assert status.is_alive is True
        assert status.is_completed is False
        assert status.should_abort is False

    def test_turn_duration_recent(self):
        """最近 5 秒内有 turn_duration → is_alive=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=5)).isoformat(),
                "turn_duration": 1.8,
            }
        ]

        status = detector.detect(events)

        assert status.is_alive is True


class TestL2ProgressDetection:
    """测试 L2 级检测：progress 事件"""

    def test_progress_event_present(self):
        """progress 事件存在 → is_alive=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [{"timestamp": now.isoformat(), "type": "progress", "progress": 0.5}]

        status = detector.detect(events)

        assert status.is_alive is True
        assert status.is_completed is False
        assert status.should_abort is False

    def test_progress_event_recent(self):
        """最近 3 秒内有 progress → is_alive=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=3)).isoformat(),
                "type": "progress",
                "progress": 0.8,
            }
        ]

        status = detector.detect(events)

        assert status.is_alive is True


class TestEmptyEvents:
    """测试空事件列表"""

    def test_empty_events_list(self):
        """空事件列表 → 返回默认状态"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)

        status = detector.detect([])

        assert status.is_alive is False
        assert status.is_completed is False
        assert status.should_abort is False

    def test_none_events(self):
        """None 事件列表 → 返回默认状态"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)

        status = detector.detect(None)  # type: ignore

        assert status.is_alive is False
        assert status.is_completed is False
        assert status.should_abort is False


class TestTimestampParsing:
    """测试时间戳解析"""

    def test_iso8601_with_z(self):
        """解析 ISO 8601 格式（Z 后缀）"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": now.isoformat().replace("+00:00", "Z"),
                "type": "message",
                "role": "assistant",
                "turn_duration": 1.0,
            }
        ]

        status = detector.detect(events)
        assert status.is_alive is True

    def test_unix_timestamp(self):
        """解析 Unix 时间戳（秒）"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [{"timestamp": now.timestamp(), "type": "progress", "progress": 0.5}]

        status = detector.detect(events)
        assert status.is_alive is True

    def test_created_at_fallback(self):
        """备选使用 created_at 字段"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "created_at": now.isoformat(),
                "type": "message",
                "role": "assistant",
                "turn_duration": 1.5,
            }
        ]

        status = detector.detect(events)
        assert status.is_alive is True

    def test_invalid_timestamp_ignored(self):
        """无效时间戳被忽略"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {"timestamp": "invalid-timestamp", "type": "message"},
            {"timestamp": now.isoformat(), "type": "progress", "progress": 0.5},
        ]

        status = detector.detect(events)
        # 第二个事件有效，应检测到活跃
        assert status.is_alive is True

    def test_no_timestamp_field(self):
        """无时间戳字段的事件被忽略"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        datetime.now(timezone.utc)

        events = [{"type": "message", "role": "assistant", "turn_duration": 1.0}]

        status = detector.detect(events)
        # 无有效时间戳，返回默认状态
        assert status.is_alive is False


class TestPriorityAndCombination:
    """测试检测优先级和组合场景"""

    def test_stop_reason_has_highest_priority(self):
        """stop_reason 优先级最高，即使有 turn_duration"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {"timestamp": now.isoformat(), "turn_duration": 2.5},
            {
                "timestamp": (now + timedelta(seconds=1)).isoformat(),
                "type": "progress",
                "progress": 0.8,
            },
            {
                "timestamp": (now + timedelta(seconds=2)).isoformat(),
                "stop_reason": "end_turn",
            },
        ]

        status = detector.detect(events)

        # L3 优先，忽略 L1/L2
        assert status.is_completed is True
        assert status.is_alive is False
        assert status.should_abort is False

    def test_both_turn_duration_and_progress(self):
        """同时存在 turn_duration 和 progress → is_alive=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {"timestamp": now.isoformat(), "turn_duration": 2.5},
            {
                "timestamp": (now + timedelta(seconds=1)).isoformat(),
                "type": "progress",
                "progress": 0.5,
            },
        ]

        status = detector.detect(events)

        assert status.is_alive is True

    def test_timeout_overrides_alive(self):
        """超时检测优先于活跃检测"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=31)).isoformat(),
                "type": "assistant",  # 必须是 assistant 类型才触发 L4
                "turn_duration": 2.5,
            }
        ]

        status = detector.detect(events)

        # L4 超时触发，忽略 L1 活跃标志
        assert status.is_completed is True
        assert status.is_alive is False

    def test_force_timeout_overrides_heartbeat_timeout(self):
        """强制超时优先于心跳超时"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=301)).isoformat(),
                "turn_duration": 2.5,
            }
        ]

        status = detector.detect(events)

        # L5 强制超时触发
        assert status.should_abort is True
        assert status.is_completed is False


class TestMultipleEvents:
    """测试多事件场景"""

    def test_lastest_event_determines_status(self):
        """最新事件决定状态"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=40)).isoformat(),
                "turn_duration": 1.0,
            },
            {
                "timestamp": (now - timedelta(seconds=5)).isoformat(),
                "type": "progress",
                "progress": 0.8,
            },
        ]

        status = detector.detect(events)

        # 最新事件在 5 秒前，未超时
        assert status.is_alive is True
        assert status.is_completed is False

    def test_old_events_only(self):
        """所有事件都过期且最新是 assistant 类型 → is_completed=True"""
        detector = HeartbeatDetector(heartbeat_timeout=30, force_timeout=300)
        now = datetime.now(timezone.utc)

        events = [
            {
                "timestamp": (now - timedelta(seconds=35)).isoformat(),
                "type": "assistant",
                "turn_duration": 1.0,
            },
            {
                "timestamp": (now - timedelta(seconds=31)).isoformat(),
                "type": "progress",
                "progress": 0.5,
            },
        ]

        status = detector.detect(events)

        # 最新事件在 31 秒前，超过心跳超时，且有 assistant 类型
        assert status.is_completed is True
        assert status.is_alive is False
