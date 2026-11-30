"""
文档发布器模块

集成 converter 模块，提供 Markdown → 飞书文档的转换和发布功能，
以及飞书文档内容读取功能。
"""

import logging
from pathlib import Path
from typing import Optional

from .converter.creator.document_creator import DocumentCreator

logger = logging.getLogger(__name__)


class DocumentPublisher:
    """
    文档发布器

    负责将 Markdown 内容转换为飞书文档并发布。
    """

    def __init__(self, app_id: str, app_secret: str):
        """
        参数：
            app_id: 飞书应用 ID
            app_secret: 飞书应用密钥
        """
        self._app_id = app_id
        self._app_secret = app_secret
        self._creator = None

    def publish_markdown(
        self, title: str, content: str, base_path: Optional[str] = None
    ) -> Optional[str]:
        """
        发布 Markdown 内容为飞书文档

        参数：
            title: 文档标题
            content: Markdown 内容
            base_path: 基础路径（用于解析相对路径的图片）

        返回：
            Optional[str]: 文档 URL，失败返回 None
        """
        if not self._creator:
            self._creator = DocumentCreator(self._app_id, self._app_secret)

        try:
            doc_url = self._creator.create_from_markdown(
                md_content=content, title=title, base_path=base_path
            )
            logger.info(f"文档发布成功: {doc_url}")
            return doc_url

        except Exception as e:
            logger.error(f"文档发布失败: {e}")
            return None

    def publish_markdown_file(
        self, md_file: str, title: Optional[str] = None
    ) -> Optional[str]:
        """
        发布 Markdown 文件为飞书文档

        参数：
            md_file: Markdown 文件路径
            title: 文档标题（可选，默认使用文件名）

        返回：
            Optional[str]: 文档 URL，失败返回 None
        """
        md_path = Path(md_file)
        if not md_path.exists():
            logger.error(f"Markdown 文件不存在: {md_file}")
            return None

        if not title:
            title = md_path.stem

        if not self._creator:
            self._creator = DocumentCreator(self._app_id, self._app_secret)

        try:
            doc_url = self._creator.create_from_file(md_file=md_file, title=title)
            logger.info(f"文档发布成功: {doc_url}")
            return doc_url

        except Exception as e:
            logger.error(f"文档发布失败: {e}")
            return None
