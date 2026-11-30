"""
RPA Bridge 多模态注入回归测试

测试附件路径文本生成、tool_mode 提示注入、纯图片消息不被跳过。
验证附件路径与纯文本消息的注入行为。
"""

from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from src.processors.base_rpa import BaseRPABridge

# --- 创建可测试的具体子类 ---


class MockRPABridge(BaseRPABridge):
    """用于测试的 RPA Bridge 具体子类"""

    def __init__(self, **kwargs):
        # 避免初始化时访问真实文件系统和数据库
        self.name = kwargs.get("name", "test_bridge")
        self.poll_interval = kwargs.get("poll_interval", 5)
        self.bot_names = kwargs.get("bot_names", ["astra"])
        self._running = False
        self._processing_messages = set()
        self.message_router = None
        self.started_at = datetime.now()
        self._inject_calls = []  # 记录注入调用
        self.project_root = Path("/tmp/test_project")

    def find_target_window(self, session=None) -> dict:
        """模拟找到目标窗口"""
        return {"found": True, "window_id": "mock_window"}

    def inject_text(self, text: str, window_info=None) -> tuple:
        """模拟文本注入，记录注入内容"""
        self._inject_calls.append(text)
        return (True, "Injected successfully")


@pytest.fixture
def rpa_bridge():
    """创建测试用 RPA Bridge"""
    return MockRPABridge(name="test_bridge", bot_names=["astra"])


class TestRPAInjectImagePath:
    """RPA 注入图片路径测试"""

    def test_rpa_inject_image_path(self, rpa_bridge):
        """图片消息注入后，注入文本应包含 '[图片消息] 已保存到: /path'"""
        message = {
            "message_id": "om_rpa_img_001",
            "chat_id": "oc_chat_001",
            "bot_id": "astra",
            "chat_type": "p2p",
            "type": "image",
            "text": "[图片消息] 已保存到: /data/attachments/images/20260318/screenshot.png",
            "requires_tool_mode": True,
            "has_attachments": True,
            "attachments": [
                {
                    "file_key": "img_v3_rpa_key",
                    "file_type": "image",
                    "filename": "screenshot.png",
                    "local_path": "/data/attachments/images/20260318/screenshot.png",
                }
            ],
        }

        # 需要 mock mark_as_processed 避免数据库调用
        with patch.object(rpa_bridge, "mark_as_processed", return_value=True):
            result = rpa_bridge.process_message(message)

        assert result is True, "处理应成功"
        assert len(rpa_bridge._inject_calls) > 0, "应有注入调用"

        injected_text = rpa_bridge._inject_calls[-1]
        assert "[图片消息]" in injected_text, "注入文本应包含 '[图片消息]' 标识"
        assert (
            "/data/attachments/images/20260318/screenshot.png" in injected_text
        ), "注入文本应包含图片本地路径"


class TestRPAInjectFilePath:
    """RPA 注入文件路径测试"""

    def test_rpa_inject_file_path(self, rpa_bridge):
        """文件消息注入后，注入文本应包含 '[文件消息] xxx.pdf 已保存到: /path'"""
        message = {
            "message_id": "om_rpa_file_001",
            "chat_id": "oc_chat_001",
            "bot_id": "astra",
            "chat_type": "p2p",
            "type": "file",
            "text": "[文件消息] quarterly_report.pdf 已保存到: /data/attachments/files/20260318/quarterly_report.pdf",
            "requires_tool_mode": True,
            "has_attachments": True,
            "attachments": [
                {
                    "file_key": "file_v3_rpa_key",
                    "file_type": "file",
                    "filename": "quarterly_report.pdf",
                    "local_path": "/data/attachments/files/20260318/quarterly_report.pdf",
                }
            ],
        }

        with patch.object(rpa_bridge, "mark_as_processed", return_value=True):
            result = rpa_bridge.process_message(message)

        assert result is True
        assert len(rpa_bridge._inject_calls) > 0

        injected_text = rpa_bridge._inject_calls[-1]
        assert "[文件消息]" in injected_text, "注入文本应包含 '[文件消息]' 标识"
        assert "quarterly_report.pdf" in injected_text, "注入文本应包含原始文件名"
        assert "/data/attachments/files/" in injected_text, "注入文本应包含文件本地路径"


class TestRPAToolModePrompt:
    """tool_mode 提示注入测试"""

    def test_rpa_tool_mode_prompt(self, rpa_bridge):
        """requires_tool_mode=True 且有附件时，注入文本应包含 Read 工具使用提示"""
        message = {
            "message_id": "om_rpa_tool_001",
            "chat_id": "oc_chat_001",
            "bot_id": "astra",
            "chat_type": "p2p",
            "type": "image",
            "text": "[图片消息] 已保存到: /data/attachments/images/20260318/analysis.png",
            "requires_tool_mode": True,
            "has_attachments": True,
            "attachments": [
                {
                    "file_key": "img_tool_key",
                    "file_type": "image",
                    "filename": "analysis.png",
                    "local_path": "/data/attachments/images/20260318/analysis.png",
                }
            ],
        }

        with patch.object(rpa_bridge, "mark_as_processed", return_value=True):
            rpa_bridge.process_message(message)

        assert len(rpa_bridge._inject_calls) > 0
        injected_text = rpa_bridge._inject_calls[-1]

        # tool_mode 时应包含 Read 工具使用提示
        assert (
            "Read" in injected_text or "读取" in injected_text
        ), "tool_mode 激活时，注入文本应包含 Read 工具使用提示"
        assert (
            "/data/attachments/images/20260318/analysis.png" in injected_text
        ), "注入文本应包含附件路径供 Read 工具读取"


class TestRPANoSkipImageOnly:
    """纯图片消息不被跳过测试"""

    def test_rpa_no_skip_image_only(self, rpa_bridge):
        """纯图片消息（无用户文字）不应被空消息检测跳过"""
        message = {
            "message_id": "om_rpa_imgonly_001",
            "chat_id": "oc_chat_001",
            "bot_id": "astra",
            "chat_type": "p2p",
            "type": "image",
            "text": "",  # 无文字内容
            "requires_tool_mode": True,
            "has_attachments": True,
            "attachments": [
                {
                    "file_key": "img_only_key",
                    "file_type": "image",
                    "filename": "standalone.png",
                    "local_path": "/data/attachments/images/20260318/standalone.png",
                }
            ],
        }

        with patch.object(rpa_bridge, "mark_as_processed", return_value=True):
            rpa_bridge.process_message(message)

        # 当前实现：text 为空时 process_message 会跳过（标记 processed 但不注入）
        # 修复后：有附件的消息即使 text 为空也应执行注入
        assert (
            len(rpa_bridge._inject_calls) > 0
        ), "纯图片消息（有附件但无文字）不应被跳过，应注入附件路径"
        injected_text = rpa_bridge._inject_calls[-1]
        assert "/data/attachments/images/20260318/standalone.png" in injected_text


class TestRPATextOnlyBackwardCompat:
    """纯文本消息向后兼容测试"""

    def test_rpa_text_only_unchanged(self, rpa_bridge):
        """纯文本消息行为不变（向后兼容）"""
        message = {
            "message_id": "om_rpa_text_001",
            "chat_id": "oc_chat_001",
            "bot_id": "astra",
            "chat_type": "p2p",
            "type": "text",
            "text": "这是一条普通文本消息",
            "requires_tool_mode": False,
            "has_attachments": False,
            "attachments": [],
        }

        with patch.object(rpa_bridge, "mark_as_processed", return_value=True):
            result = rpa_bridge.process_message(message)

        assert result is True
        assert len(rpa_bridge._inject_calls) > 0

        injected_text = rpa_bridge._inject_calls[-1]
        # 纯文本消息应直接注入原始文本（+安全前缀）
        assert "这是一条普通文本消息" in injected_text
        # 不应有附件相关的标识
        assert "[图片消息]" not in injected_text
        assert "[文件消息]" not in injected_text

    def test_rpa_text_only_no_tool_mode_prompt(self, rpa_bridge):
        """纯文本消息不应包含 Read 工具提示"""
        message = {
            "message_id": "om_rpa_text_no_tool_002",
            "chat_id": "oc_chat_001",
            "bot_id": "astra",
            "chat_type": "p2p",
            "type": "text",
            "text": "帮我查一下数据",
            "requires_tool_mode": False,
            "has_attachments": False,
            "attachments": [],
        }

        with patch.object(rpa_bridge, "mark_as_processed", return_value=True):
            rpa_bridge.process_message(message)

        assert len(rpa_bridge._inject_calls) > 0
        injected_text = rpa_bridge._inject_calls[-1]

        # 纯文本不应有"请使用 Read 工具读取"这类附件提示
        # 注意：安全前缀中的文字不算
        text_after_safety = (
            injected_text.split("!!】")[-1]
            if "!!】" in injected_text
            else injected_text
        )
        has_read_prompt = "请使用 Read 工具读取以下附件" in text_after_safety
        assert not has_read_prompt, "纯文本消息不应包含 Read 工具附件读取提示"


class TestRPAGetUnprocessedWithAttachments:
    """get_unprocessed_messages 提取附件信息测试"""

    def test_get_unprocessed_includes_attachment_info(self, rpa_bridge):
        """验证 get_unprocessed_messages 返回的消息字典包含附件信息"""
        # 构造 mock 数据库中有附件的消息
        mock_msg = Mock()
        mock_msg.message_id = "om_unprocessed_att_001"
        mock_msg.chat_id = "oc_chat_001"
        mock_msg.message_type = "image"
        mock_msg.content = {
            "text": "[图片消息] 已保存到: /data/attachments/images/photo.png",
        }
        mock_msg.created_at = datetime.now()
        # 新字段：模型扩展后应有
        mock_msg.has_attachments = True
        mock_msg.attachments = [
            {
                "file_key": "img_key",
                "file_type": "image",
                "filename": "photo.png",
                "local_path": "/data/attachments/images/photo.png",
            }
        ]

        with patch("src.processors.base_rpa.get_db_session") as mock_db:
            mock_session = MagicMock()
            mock_db.return_value.__enter__ = Mock(return_value=mock_session)
            mock_db.return_value.__exit__ = Mock(return_value=False)
            mock_session.query.return_value.filter.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
                mock_msg
            ]

            messages = rpa_bridge.get_unprocessed_messages()

        assert len(messages) > 0, "应返回未处理的消息"
        msg = messages[0]
        # 修复后 get_unprocessed_messages 应提取附件信息
        assert "has_attachments" in msg, "返回字典应包含 has_attachments 字段"
        assert "attachments" in msg, "返回字典应包含 attachments 字段"
        assert msg["has_attachments"] is True
        assert len(msg["attachments"]) == 1
        assert (
            msg["attachments"][0]["local_path"] == "/data/attachments/images/photo.png"
        )
