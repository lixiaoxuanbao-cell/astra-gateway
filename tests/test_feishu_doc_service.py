"""
飞书文档镜像服务测试：同文件 → 同文档（原地重写，链接不变）

核心契约：
1. 首次同步 → 创建文档（入指定文件夹），映射持久化
2. 同键再次同步 → 原地重写同一 doc_id，链接不变
3. 原地重写失败 → 降级重建，link_stable=False 如实上报
4. 映射文件损坏 → 自愈重建，不阻断同步
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from src.services.feishu_doc_service import FeishuDocError, FeishuDocService

CREATOR_PATH = (
    "src.services.channels.feishu.converter.creator.document_creator" ".DocumentCreator"
)


def _make_service(tmp_path, monkeypatch, creator):
    monkeypatch.setenv("FEISHU_DOC_FOLDER_TOKEN", "fld_test")
    with patch(CREATOR_PATH, return_value=creator):
        svc = FeishuDocService(
            app_id="ai", app_secret="as", map_file=str(tmp_path / "map.json")
        )
    return svc


@pytest.mark.unit
class TestSyncContent:
    def test_first_sync_creates_doc_and_persists_map(self, tmp_path, monkeypatch):
        creator = MagicMock()
        creator.create_from_markdown.return_value = "https://open.feishu.cn/docx/docAAA"
        svc = _make_service(tmp_path, monkeypatch, creator)

        result = svc.sync_content("/tmp/x.md", "标题", "# 内容")

        assert result == {
            "doc_id": "docAAA",
            "url": "https://open.feishu.cn/docx/docAAA",
            "created": True,
            "link_stable": True,
        }
        creator.create_from_markdown.assert_called_once_with(
            md_content="# 内容", title="标题", folder_token="fld_test"
        )
        creator.rewrite_from_markdown.assert_not_called()
        saved = json.loads((tmp_path / "map.json").read_text())
        assert saved["/tmp/x.md"]["doc_id"] == "docAAA"

    def test_second_sync_rewrites_same_doc_link_stable(self, tmp_path, monkeypatch):
        creator = MagicMock()
        creator.create_from_markdown.return_value = "https://open.feishu.cn/docx/docAAA"
        creator.rewrite_from_markdown.return_value = (
            "https://open.feishu.cn/docx/docAAA"
        )
        svc = _make_service(tmp_path, monkeypatch, creator)
        svc.sync_content("/tmp/x.md", "标题", "# v1")

        result = svc.sync_content("/tmp/x.md", "标题", "# v2")

        assert result["created"] is False
        assert result["link_stable"] is True
        assert result["doc_id"] == "docAAA"
        creator.rewrite_from_markdown.assert_called_once_with("docAAA", "# v2", "标题")
        # 第二次不应再创建
        assert creator.create_from_markdown.call_count == 1

    def test_rewrite_failure_recreates_and_reports_unstable(
        self, tmp_path, monkeypatch
    ):
        creator = MagicMock()
        creator.create_from_markdown.return_value = "https://open.feishu.cn/docx/docBBB"
        creator.rewrite_from_markdown.side_effect = Exception("doc deleted")
        svc = _make_service(tmp_path, monkeypatch, creator)
        # 预置旧映射
        svc._map = {"/tmp/x.md": {"doc_id": "docAAA", "title": "t"}}

        result = svc.sync_content("/tmp/x.md", "标题", "# v2")

        assert result["created"] is True
        assert result["link_stable"] is False
        assert result["doc_id"] == "docBBB"
        saved = json.loads((tmp_path / "map.json").read_text())
        assert saved["/tmp/x.md"]["doc_id"] == "docBBB"

    def test_empty_file_key_rejected(self, tmp_path, monkeypatch):
        creator = MagicMock()
        svc = _make_service(tmp_path, monkeypatch, creator)

        with pytest.raises(FeishuDocError):
            svc.sync_content("  ", "t", "# c")

    def test_corrupted_map_self_heals(self, tmp_path, monkeypatch):
        creator = MagicMock()
        creator.create_from_markdown.return_value = "https://open.feishu.cn/docx/docCCC"
        (tmp_path / "map.json").write_text("{broken json")
        monkeypatch.setenv("FEISHU_DOC_FOLDER_TOKEN", "fld_test")
        with patch(CREATOR_PATH, return_value=creator):
            svc = FeishuDocService(
                app_id="ai", app_secret="as", map_file=str(tmp_path / "map.json")
            )

        result = svc.sync_content("/tmp/x.md", "t", "# c")

        assert result["doc_id"] == "docCCC"
