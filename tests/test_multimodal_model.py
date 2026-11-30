"""
TDD RED 阶段 - ReceivedMessage 模型多模态字段测试

测试 ReceivedMessage 的 attachments 和 has_attachments 字段。
预期：全部 FAIL，因为模型尚未添加这些字段。
"""

from src.models.received_message import ReceivedMessage


class TestReceivedMessageAttachments:
    """ReceivedMessage 模型附件字段测试"""

    def test_received_message_with_attachments(self, db_session, test_consumer):
        """验证创建带附件的消息时，JSON 字段正确存储附件元数据"""
        attachments_data = [
            {
                "file_key": "img_v3_test_key_001",
                "file_type": "image",
                "filename": "screenshot.png",
                "local_path": "/data/attachments/images/20260318/screenshot.png",
                "size": 204800,
            },
            {
                "file_key": "file_v3_test_key_002",
                "file_type": "file",
                "filename": "report.pdf",
                "local_path": "/data/attachments/files/20260318/report.pdf",
                "size": 1048576,
            },
        ]

        msg = ReceivedMessage(
            message_id="om_test_attach_001",
            consumer_id=test_consumer.consumer_id,
            bot_id="astra",
            message_type="image",
            content={"text": "请分析这张图片"},
            attachments=attachments_data,
            has_attachments=True,
            sender_id="ou_user_001",
            chat_id="oc_chat_001",
        )
        db_session.add(msg)
        db_session.commit()
        db_session.refresh(msg)

        # 验证附件字段正确持久化
        assert msg.has_attachments is True
        assert isinstance(msg.attachments, list)
        assert len(msg.attachments) == 2
        assert msg.attachments[0]["file_key"] == "img_v3_test_key_001"
        assert msg.attachments[0]["file_type"] == "image"
        assert msg.attachments[1]["filename"] == "report.pdf"
        assert (
            msg.attachments[1]["local_path"]
            == "/data/attachments/files/20260318/report.pdf"
        )

    def test_received_message_default_no_attachments(self, db_session, test_consumer):
        """验证默认情况下 has_attachments=False, attachments=[] 空列表"""
        msg = ReceivedMessage(
            message_id="om_test_default_002",
            consumer_id=test_consumer.consumer_id,
            bot_id="astra",
            message_type="text",
            content={"text": "普通文本消息"},
            sender_id="ou_user_001",
            chat_id="oc_chat_001",
        )
        db_session.add(msg)
        db_session.commit()
        db_session.refresh(msg)

        # 新字段应有安全的默认值
        assert msg.has_attachments is False
        assert msg.attachments == [] or msg.attachments is None
        # 强校验：默认为空列表（而非 None）
        assert msg.attachments == []

    def test_received_message_attachment_serialization(self, db_session, test_consumer):
        """验证 to_dict() 方法输出包含 attachments 和 has_attachments 信息"""
        attachments_data = [
            {
                "file_key": "img_v3_serial_key",
                "file_type": "image",
                "filename": "photo.jpg",
                "local_path": "/data/attachments/images/20260318/photo.jpg",
            }
        ]

        msg = ReceivedMessage(
            message_id="om_test_serial_003",
            consumer_id=test_consumer.consumer_id,
            bot_id="astra",
            message_type="image",
            content={"text": ""},
            attachments=attachments_data,
            has_attachments=True,
            sender_id="ou_user_001",
            chat_id="oc_chat_001",
        )
        db_session.add(msg)
        db_session.commit()
        db_session.refresh(msg)

        result = msg.to_dict()

        # to_dict() 必须包含附件相关字段
        assert "attachments" in result, "to_dict() 缺少 attachments 字段"
        assert "has_attachments" in result, "to_dict() 缺少 has_attachments 字段"
        assert result["has_attachments"] is True
        assert len(result["attachments"]) == 1
        assert result["attachments"][0]["file_key"] == "img_v3_serial_key"

    def test_received_message_multiple_attachment_types(
        self, db_session, test_consumer
    ):
        """验证同时包含多种类型附件（图片+文件+音频）时正确存储"""
        attachments_data = [
            {
                "file_key": "img_key",
                "file_type": "image",
                "filename": "pic.png",
                "local_path": "/data/attachments/images/20260318/pic.png",
            },
            {
                "file_key": "file_key",
                "file_type": "file",
                "filename": "doc.xlsx",
                "local_path": "/data/attachments/files/20260318/doc.xlsx",
            },
            {
                "file_key": "audio_key",
                "file_type": "audio",
                "filename": "voice.mp3",
                "local_path": "/data/attachments/audio/20260318/voice.mp3",
            },
        ]

        msg = ReceivedMessage(
            message_id="om_test_multi_type_004",
            consumer_id=test_consumer.consumer_id,
            bot_id="astra",
            message_type="image",
            content={"text": "多附件消息"},
            attachments=attachments_data,
            has_attachments=True,
            sender_id="ou_user_001",
            chat_id="oc_chat_001",
        )
        db_session.add(msg)
        db_session.commit()
        db_session.refresh(msg)

        assert len(msg.attachments) == 3
        types = [att["file_type"] for att in msg.attachments]
        assert "image" in types
        assert "file" in types
        assert "audio" in types

    def test_received_message_empty_attachments_list(self, db_session, test_consumer):
        """验证显式传入空附件列表时，has_attachments 应为 False"""
        msg = ReceivedMessage(
            message_id="om_test_empty_att_005",
            consumer_id=test_consumer.consumer_id,
            bot_id="astra",
            message_type="text",
            content={"text": "显式空附件"},
            attachments=[],
            has_attachments=False,
            sender_id="ou_user_001",
            chat_id="oc_chat_001",
        )
        db_session.add(msg)
        db_session.commit()
        db_session.refresh(msg)

        assert msg.has_attachments is False
        assert msg.attachments == []
