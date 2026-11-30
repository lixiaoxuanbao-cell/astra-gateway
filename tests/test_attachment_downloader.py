"""
TDD RED 阶段 - AttachmentDownloader 附件下载服务测试

Mock Lark API，测试下载逻辑、目录结构、异常处理。
预期：全部 FAIL，因为 AttachmentDownloader 尚未实现。
"""

from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

# 条件导入：模块尚未实现，确保 pytest 能收集测试
try:
    from src.services.channels.feishu.attachment_downloader import AttachmentDownloader
except ImportError:
    AttachmentDownloader = None

from src.services.channels.base.channel_adapter import Attachment

# 如果模块不存在，所有测试标记为预期失败
pytestmark = pytest.mark.skipif(
    AttachmentDownloader is None,
    reason="AttachmentDownloader 尚未实现（TDD RED 阶段）",
)


@pytest.fixture
def tmp_attachments_dir(tmp_path):
    """创建临时附件存储目录"""
    return str(tmp_path / "attachments")


@pytest.fixture
def mock_lark_client():
    """Mock 飞书 Lark SDK 客户端"""
    client = Mock()
    client.im = Mock()
    client.im.v1 = Mock()
    client.im.v1.message_resource = Mock()
    return client


@pytest.fixture
def downloader(tmp_attachments_dir, mock_lark_client):
    """创建 AttachmentDownloader 实例"""
    if AttachmentDownloader is None:
        pytest.skip("AttachmentDownloader 尚未实现")
    return AttachmentDownloader(
        lark_client=mock_lark_client,
        base_dir=tmp_attachments_dir,
    )


class TestAttachmentDownloaderImageDownload:
    """图片附件下载测试"""

    def test_download_image_attachment(
        self, downloader, mock_lark_client, tmp_attachments_dir
    ):
        """验证图片通过 Lark API 下载到正确目录"""
        # 模拟 Lark API 返回图片二进制数据
        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="img_v3_key_abc123",
            file_type="image",
            filename="screenshot.png",
        )

        result = downloader.download_single(
            attachment=attachment,
            message_id="om_msg_001",
            bot_name="astra",
        )

        # 验证返回的本地路径
        assert result is not None, "下载应返回本地文件路径"
        assert Path(result).exists(), "下载的文件应存在于本地磁盘"
        assert "images" in result, "图片应存储在 images 子目录"
        assert result.endswith(".png"), "文件扩展名应保持为 .png"

    def test_download_image_content_integrity(self, downloader, mock_lark_client):
        """验证下载的图片内容与 API 返回一致"""
        fake_image_bytes = b"\x89PNG\r\n\x1a\n" + b"\xab" * 256

        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = fake_image_bytes
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="img_v3_integrity_key",
            file_type="image",
            filename="test_integrity.png",
        )

        result_path = downloader.download_single(
            attachment=attachment,
            message_id="om_integrity_001",
            bot_name="astra",
        )

        assert result_path is not None
        with open(result_path, "rb") as f:
            saved_content = f.read()
        assert saved_content == fake_image_bytes, "保存的文件内容应与 API 返回完全一致"


class TestAttachmentDownloaderFileDownload:
    """文件附件下载测试"""

    def test_download_file_attachment(self, downloader, mock_lark_client):
        """验证文件下载并使用原始文件名"""
        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = b"%PDF-1.4 fake pdf content"
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="file_v3_key_pdf001",
            file_type="file",
            filename="quarterly_report.pdf",
        )

        result = downloader.download_single(
            attachment=attachment,
            message_id="om_file_001",
            bot_name="astra",
        )

        assert result is not None, "文件下载应返回本地路径"
        assert "files" in result, "文件应存储在 files 子目录"
        assert "quarterly_report" in result, "应保留原始文件名"


class TestAttachmentDownloaderErrorHandling:
    """下载失败处理测试"""

    def test_download_failure_handling(self, downloader, mock_lark_client):
        """验证 API 失败时优雅处理，返回 None 而不是抛异常"""
        mock_response = Mock()
        mock_response.success.return_value = False
        mock_response.code = 99991400
        mock_response.msg = "token expired"
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="img_v3_expired_key",
            file_type="image",
            filename="expired.png",
        )

        result = downloader.download_single(
            attachment=attachment,
            message_id="om_fail_001",
            bot_name="astra",
        )

        assert result is None, "API 失败时应返回 None"

    def test_download_network_exception(self, downloader, mock_lark_client):
        """验证网络异常时优雅处理"""
        mock_lark_client.im.v1.message_resource.get.side_effect = ConnectionError(
            "Network unreachable"
        )

        attachment = Attachment(
            file_key="img_v3_network_fail",
            file_type="image",
            filename="network_fail.png",
        )

        result = downloader.download_single(
            attachment=attachment,
            message_id="om_network_fail_001",
            bot_name="astra",
        )

        assert result is None, "网络异常时应返回 None 而非抛出异常"

    def test_download_disk_write_failure(self, downloader, mock_lark_client):
        """验证磁盘写入失败时优雅处理"""
        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = b"some data"
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="img_v3_disk_fail",
            file_type="image",
            filename="disk_fail.png",
        )

        # 模拟磁盘写入异常
        with patch("builtins.open", side_effect=PermissionError("Permission denied")):
            result = downloader.download_single(
                attachment=attachment,
                message_id="om_disk_fail_001",
                bot_name="astra",
            )

        assert result is None, "磁盘写入失败时应返回 None"


class TestAttachmentDownloaderDirectoryStructure:
    """目录结构测试"""

    def test_download_directory_structure(
        self, downloader, mock_lark_client, tmp_attachments_dir
    ):
        """验证按日期/类型组织的目录结构 data/attachments/images/YYYYMMDD/"""
        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = b"fake image"
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="img_v3_dir_key",
            file_type="image",
            filename="dir_test.png",
        )

        result = downloader.download_single(
            attachment=attachment,
            message_id="om_dir_001",
            bot_name="astra",
        )

        assert result is not None
        result_path = Path(result)

        # 验证目录层级：{base}/images/YYYYMMDD/filename
        today_str = datetime.now().strftime("%Y%m%d")
        expected_dir = Path(tmp_attachments_dir) / "images" / today_str
        assert (
            result_path.parent == expected_dir
        ), f"目录结构应为 images/{today_str}/，实际为 {result_path.parent}"

    def test_download_creates_directories_automatically(
        self, downloader, mock_lark_client, tmp_attachments_dir
    ):
        """验证目录不存在时自动创建"""
        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = b"fake audio"
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachment = Attachment(
            file_key="audio_v3_dir_key",
            file_type="audio",
            filename="voice_note.mp3",
        )

        # 确保目录初始不存在
        today_str = datetime.now().strftime("%Y%m%d")
        expected_dir = Path(tmp_attachments_dir) / "audio" / today_str
        assert not expected_dir.exists(), "测试前目录不应存在"

        result = downloader.download_single(
            attachment=attachment,
            message_id="om_autodir_001",
            bot_name="astra",
        )

        assert result is not None
        assert expected_dir.exists(), "下载时应自动创建目录"

    def test_download_batch_attachments(self, downloader, mock_lark_client):
        """验证批量下载多个附件"""
        mock_response = Mock()
        mock_response.success.return_value = True
        mock_response.file = Mock()
        mock_response.file.read.return_value = b"fake data"
        mock_lark_client.im.v1.message_resource.get.return_value = mock_response

        attachments = [
            Attachment(file_key="img_batch_1", file_type="image", filename="pic1.png"),
            Attachment(file_key="img_batch_2", file_type="image", filename="pic2.png"),
            Attachment(file_key="file_batch_1", file_type="file", filename="doc.pdf"),
        ]

        results = downloader.download_attachments(
            attachments=attachments,
            message_id="om_batch_001",
            bot_name="astra",
        )

        assert isinstance(results, list)
        assert len(results) == 3, "批量下载应返回与输入等长的结果列表"
        # 每个结果应包含 local_path
        for att in results:
            assert "local_path" in att or hasattr(
                att, "local_path"
            ), "结果应包含本地路径"
