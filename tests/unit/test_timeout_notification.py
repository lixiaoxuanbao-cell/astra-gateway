import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import dotenv

_root = Path(__file__).resolve().parent.parent.parent
dotenv.load_dotenv(_root / ".env", override=False)

from src.processors.base_rpa import BaseRPABridge
from src.services.channels.base.channel_sender import SendResult


class DummyRPABridge(BaseRPABridge):
    def __init__(self):
        # 避免单例锁冲突，直接设置必需属性
        self.name = "dummy_rpa"
        self.poll_interval = 5
        self.bot_names = ["ops"]
        self.consumer_id = "antigravity"
        self._alert_cooldowns = {}
        self.started_at = datetime.now()

    def _acquire_singleton_lock(self):
        pass

    def find_target_window(self, session=None):
        return {"found": True, "app": "Antigravity", "output": "FOUND|Antigravity"}

    def inject_text(self, text: str, **kwargs):
        return True, "injected"

    def get_input_state(self):
        return True, "ready"


class TestTimeoutNotification(unittest.TestCase):
    def setUp(self):
        self.bridge = DummyRPABridge()

    @patch("src.core.health.check_database", return_value="ok")
    def test_diagnose_system_status(self, mock_db):
        diagnosis = self.bridge.diagnose_system_status()
        self.assertEqual(diagnosis["db_status"], "ok")
        self.assertEqual(diagnosis["window_status"], "found")
        self.assertEqual(diagnosis["input_status"], "ready")

    @patch("src.services.sender_service.get_sender_service")
    @patch("src.core.health.check_database", return_value="ok")
    def test_notify_timeout_sender_service_success(self, mock_db, mock_get_sender):
        mock_sender = MagicMock()
        mock_sender.send_card.return_value = SendResult.success_result("msg_test_123")
        mock_get_sender.return_value = mock_sender

        msg = MagicMock()
        msg.message_id = "om_test_timeout_001"
        msg.bot_id = "ops"
        msg.chat_id = "oc_test_chat_001"
        msg.created_at = datetime(2026, 9, 2, 6, 30, 0)
        msg.content = {"text": "Hello test timeout message"}

        self.bridge._notify_timeout(msg)

        mock_sender.send_card.assert_called_once()
        args, kwargs = mock_sender.send_card.call_args
        self.assertEqual(kwargs["bot_id"], "ops")
        self.assertEqual(kwargs["chat_id"], "oc_test_chat_001")
        self.assertIn("PostgreSQL 数据库", kwargs["content"])
        self.assertIn("IDE 目标窗口", kwargs["content"])
        self.assertIn("om_test_timeout_001", kwargs["content"])

        # 验证冷却期记录
        self.assertIn("oc_test_chat_001", self.bridge._alert_cooldowns)

    @patch("src.services.sender_service.get_sender_service")
    def test_notify_timeout_cooldown(self, mock_get_sender):
        mock_sender = MagicMock()
        mock_get_sender.return_value = mock_sender

        msg = MagicMock()
        msg.message_id = "om_test_timeout_002"
        msg.bot_id = "ops"
        msg.chat_id = "oc_test_chat_002"
        msg.created_at = datetime.now()
        msg.content = {"text": "Test"}

        # 预设上次告警时间为 10 秒前 (< 300s)
        self.bridge._alert_cooldowns["oc_test_chat_002"] = time.time() - 10

        self.bridge._notify_timeout(msg)

        # 处于冷却期，不应调用 send_card
        mock_sender.send_card.assert_not_called()


if __name__ == "__main__":
    unittest.main()
