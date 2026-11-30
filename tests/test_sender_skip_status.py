"""
silent_skip 状态如实记录测试（2026-08-24 故障修复）

故障回放：无 chat_id 的回复被 FeishuSender 静默跳过，
但以 success+sent 落库（feishu_message_id=silent_skip_no_target），
监控完全失真 —— 9 条回复丢失而系统显示全部"已发送"。

修复后：SendStatus.SKIPPED + SentMessage.mark_as_skipped +
dispatcher 分流，DB 状态如实为 skipped。
"""

from unittest.mock import MagicMock

from src.models.sent_message import SentMessage
from src.services.channels.base.channel_sender import (
    MessageType,
    SendMessage,
    SendResult,
    SendStatus,
)
from src.services.channels.feishu.sender import FeishuSender
from src.services.message_dispatcher import MessageDispatcher


class TestSendStatusEnum:
    def test_skipped_enum_exists(self):
        assert SendStatus.SKIPPED.value == "skipped"


class TestSentMessageMarkAsSkipped:
    def test_mark_as_skipped_sets_truthful_fields(self):
        msg = SentMessage(feishu_message_id="om_stale")
        msg.sent_at = "2026-08-24 00:00:00"  # 模拟曾被误标

        msg.mark_as_skipped(reason="no_target: 缺少 chat_id")

        assert msg.status == "skipped"
        assert msg.feishu_message_id is None
        assert msg.sent_at is None
        assert msg.error_message == "no_target: 缺少 chat_id"

    def test_skipped_not_retryable(self):
        msg = SentMessage(retry_count=0, max_retries=3)
        msg.mark_as_skipped(reason="x")
        assert msg.can_retry() is False


class TestFeishuSenderSkipResult:
    def test_no_receiver_returns_skipped_result(self):
        sender = FeishuSender(app_id="dummy", app_secret="dummy")
        message = SendMessage(
            message_type=MessageType.TEXT,
            content="测试无目标消息",
            chat_id=None,
            open_id=None,
        )

        receiver_type, receiver_id, result = sender._resolve_receiver(message)

        assert receiver_type is None and receiver_id is None
        assert result is not None
        assert result.success is True  # 不触发调用方重试风暴
        assert result.status == SendStatus.SKIPPED
        assert result.platform_message_id == "silent_skip_no_target"
        assert result.error_message  # 必须带可排查的错误说明


class TestDispatcherSkippedPath:
    def test_handle_result_skipped_records_skipped_not_sent(self):
        dispatcher = MagicMock(spec=[])
        dispatcher._db = MagicMock()

        record = SentMessage(message_id="msg_test_skip")
        send_result = SendResult(
            success=True,
            status=SendStatus.SKIPPED,
            message_id="msg_silent_skip",
            platform_message_id="silent_skip_no_target",
            error_message="no_target: 消息未投递",
        )

        result = MessageDispatcher._handle_result(
            dispatcher, record, send_result, MagicMock()
        )

        assert result.status == "skipped"
        assert record.status == "skipped"
        assert record.feishu_message_id is None
        dispatcher._db.commit.assert_called_once()
