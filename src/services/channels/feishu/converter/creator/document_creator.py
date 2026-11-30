"""
文档创建器模块
负责创建飞书文档并批量添加块

整合表格支持：表格通过飞书原生 Table API 创建。
"""

import logging
import os
import time
from pathlib import Path
from typing import List, Optional

import lark_oapi as lark
from lark_oapi.api.docx.v1 import *
from lark_oapi.api.docx.v1.model import *

from ..creator.block_creator import _parse_inline_styles
from ..parser.markdown_parser import MarkdownParser

logger = logging.getLogger(__name__)

BATCH_SIZE = 50


class DocumentCreator:
    """飞书文档创建器（支持表格）"""

    def __init__(self, app_id: str, app_secret: str):
        self.client = (
            lark.Client.builder().app_id(app_id).app_secret(app_secret).build()
        )

    def create_from_markdown(
        self,
        md_content: str,
        title: str,
        base_path: Optional[str] = None,
        folder_token: str = "",
    ) -> str:
        """从 Markdown 内容创建飞书文档"""
        logger.info(f"开始解析 Markdown: {title}")
        parser = MarkdownParser(self.client, base_path)
        blocks = parser.parse(md_content)
        logger.info(f"解析完成，共 {len(blocks)} 个块")

        logger.info(f"创建飞书文档: {title}")
        doc_id = self._create_document(title, folder_token=folder_token)
        logger.info(f"文档创建成功: {doc_id}")

        # 设置公开可读权限
        self._set_public_read(doc_id)

        logger.info("开始批量添加块...")
        self._batch_create_blocks(doc_id, blocks)
        logger.info("所有块添加完成")

        doc_url = f"https://open.feishu.cn/docx/{doc_id}"
        logger.info(f"文档创建完成: {doc_url}")
        return doc_url

    def create_from_file(self, md_file: str, title: Optional[str] = None) -> str:
        """从 Markdown 文件创建飞书文档"""
        md_path = Path(md_file)
        if not md_path.exists():
            raise FileNotFoundError(f"Markdown 文件不存在: {md_file}")

        with open(md_path, "r", encoding="utf-8") as f:
            md_content = f.read()

        if not title:
            title = md_path.stem

        return self.create_from_markdown(
            md_content, title, base_path=str(md_path.parent)
        )

    def rewrite_from_markdown(
        self,
        doc_id: str,
        md_content: str,
        title: str,
        base_path: Optional[str] = None,
    ) -> str:
        """原地重写已有文档（链接不变）：清空子块 → 重新填充

        用于"同一本地文件始终映射同一飞书文档"的镜像更新。
        注：SDK 文档资源无标题更新接口，标题保持首次创建时的取值。
        """
        logger.info(f"原地重写文档: {doc_id}")
        self._clear_children(doc_id)

        parser = MarkdownParser(self.client, base_path)
        blocks = parser.parse(md_content)
        self._batch_create_blocks(doc_id, blocks)

        doc_url = f"https://open.feishu.cn/docx/{doc_id}"
        logger.info(f"文档重写完成: {doc_url} ({len(blocks)} 个块)")
        return doc_url

    def _clear_children(self, doc_id: str, max_rounds: int = 50):
        """清空文档全部子块（分页列表 + 按索引批量删除，循环至空）"""
        for _ in range(max_rounds):
            count = self._count_children(doc_id)
            if count == 0:
                return
            request = (
                BatchDeleteDocumentBlockChildrenRequest.builder()
                .document_id(doc_id)
                .block_id(doc_id)
                .request_body(
                    BatchDeleteDocumentBlockChildrenRequestBody.builder()
                    .start_index(0)
                    .end_index(count)
                    .build()
                )
                .build()
            )
            response = self.client.docx.v1.document_block_children.batch_delete(request)
            if not response.success():
                raise Exception(f"清空文档块失败: {response.msg}")
            logger.info(f"  已删除 {count} 个子块")
        raise Exception(f"清空文档块未收敛（超过 {max_rounds} 轮）: {doc_id}")

    def _count_children(self, doc_id: str) -> int:
        """统计文档直接子块数量（分页累计）"""
        total = 0
        page_token = ""
        while True:
            builder = (
                GetDocumentBlockChildrenRequest.builder()
                .document_id(doc_id)
                .block_id(doc_id)
                .page_size(500)
                .document_revision_id(-1)
            )
            if page_token:
                builder = builder.page_token(page_token)
            response = self.client.docx.v1.document_block_children.get(builder.build())
            if not response.success():
                raise Exception(f"列出文档块失败: {response.msg}")
            total += len(response.data.items or [])
            page_token = getattr(response.data, "page_token", "") or ""
            if not getattr(response.data, "has_more", False) or not page_token:
                return total

    def _create_document(self, title: str, folder_token: str = "") -> str:
        """创建空白飞书文档（folder_token 为空时落在云空间根目录）"""
        request = (
            CreateDocumentRequest.builder()
            .request_body(
                CreateDocumentRequestBody.builder()
                .title(title)
                .folder_token(folder_token or "")
                .build()
            )
            .build()
        )

        response = self.client.docx.v1.document.create(request)
        if response.success():
            doc_id = response.data.document.document_id
            logger.debug(f"Creating Doc: {title}")
            logger.info(f"Doc Created: {doc_id}")
            return doc_id
        else:
            raise Exception(f"文档创建失败: {response.msg}")

    def _set_public_read(self, doc_id: str):
        """设置文档公开可读权限（从 feishu_connection 提取）"""
        try:
            import lark_oapi.api.drive.v1.model as drive_model

            perm_req = (
                drive_model.PatchPermissionPublicRequest.builder()
                .token(doc_id)
                .type("docx")
                .request_body(
                    drive_model.PermissionPublicRequest.builder()
                    .external_access(True)
                    .security_entity("anyone_can_view")
                    .comment_entity("anyone_can_view")
                    .share_entity("anyone")
                    .link_share_entity("anyone_readable")
                    .build()
                )
                .build()
            )

            logger.debug("Setting permissions to Public Read...")
            resp = self.client.drive.v1.permission_public.patch(perm_req)
            if resp.success():
                logger.info("Permissions updated: Anyone can view")
            else:
                logger.warning(f"权限设置失败: {resp.msg}，尝试降级...")
                fallback_req = (
                    drive_model.PatchPermissionPublicRequest.builder()
                    .token(doc_id)
                    .type("docx")
                    .request_body(
                        drive_model.PermissionPublicRequest.builder()
                        .external_access(True)
                        .security_entity("anyone_can_view")
                        .comment_entity("anyone_can_view")
                        .share_entity("anyone")
                        .link_share_entity("tenant_readable")
                        .build()
                    )
                    .build()
                )
                fallback_resp = self.client.drive.v1.permission_public.patch(
                    fallback_req
                )
                if fallback_resp.success():
                    logger.info("Permissions updated: Tenant can view (Fallback)")
                else:
                    logger.warning(f"权限降级也失败: {fallback_resp.msg}")
        except Exception as e:
            logger.warning(f"权限设置异常: {e}")

    def _batch_create_blocks(self, doc_id: str, blocks: List):
        """批量创建文档块（支持表格）"""
        image_blocks_info = []
        current_batch = []
        block_index = 0
        created_block_ids = []

        def flush_batch():
            if not current_batch:
                return
            batch_ids = self._create_blocks_batch(doc_id, current_batch)
            # 记录图片块信息
            for i, blk in enumerate(current_batch):
                if (
                    isinstance(blk, Block)
                    and blk.block_type == 27
                    and hasattr(blk, "_image_path")
                ):
                    image_blocks_info.append(
                        (len(created_block_ids) + i, blk._image_path)
                    )
            created_block_ids.extend(batch_ids)
            logger.info(f"  批次完成: {len(current_batch)} 个块")
            current_batch.clear()

        for item in blocks:
            block_index += 1

            # 表格块（dict 类型，需要通过 Table API 单独创建）
            if isinstance(item, dict) and item.get("block_type") == 31:
                flush_batch()
                self._create_table(doc_id, item)
                continue

            # 图片块标记
            if (
                isinstance(item, Block)
                and item.block_type == 27
                and hasattr(item, "_image_path")
            ):
                item.image = Image.builder().build()

            current_batch.append(item)
            if len(current_batch) >= BATCH_SIZE:
                flush_batch()

        flush_batch()

        # 处理图片块
        if image_blocks_info:
            logger.info(f"开始处理 {len(image_blocks_info)} 个图片块...")
            self._process_image_blocks(doc_id, image_blocks_info, created_block_ids)

        logger.info(f"Parsed {block_index} blocks.")

    def _create_blocks_batch(self, doc_id: str, blocks: List[Block]) -> List[str]:
        """创建一批文档块"""
        request = (
            CreateDocumentBlockChildrenRequest.builder()
            .document_id(doc_id)
            .block_id(doc_id)
            .request_body(
                CreateDocumentBlockChildrenRequestBody.builder()
                .children(blocks)
                .index(-1)
                .build()
            )
            .build()
        )

        response = self.client.docx.v1.document_block_children.create(request)
        if not response.success():
            raise Exception(f"批量创建块失败: {response.msg}")

        return [child.block_id for child in response.data.children]

    def _create_table(self, doc_id: str, table_meta: dict):
        """创建飞书原生表格（从 feishu_connection 提取）"""
        rows = table_meta.get("_table_data", [])
        row_count = table_meta.get("row_count", len(rows))
        col_count = table_meta.get("col_count", 0)

        if not rows or col_count == 0:
            return

        # 创建表格骨架（与 feishu_connection 一致）
        table_block = (
            Block.builder()
            .block_type(31)
            .table(
                Table.builder()
                .property(
                    TableProperty.builder()
                    .row_size(row_count)
                    .column_size(col_count)
                    .build()
                )
                .build()
            )
            .build()
        )

        try:
            req = (
                CreateDocumentBlockChildrenRequest.builder()
                .document_id(doc_id)
                .block_id(doc_id)
                .request_body(
                    CreateDocumentBlockChildrenRequestBody.builder()
                    .children([table_block])
                    .index(-1)
                    .build()
                )
                .build()
            )

            resp = self.client.docx.v1.document_block_children.create(req)

            if not resp.success():
                logger.error(f"表格创建失败: {resp.msg}")
                # 降级：将表格内容作为文本块输出
                self._create_table_fallback(doc_id, rows)
                return

            # 获取表格的 cell IDs 并填充内容
            table_block_data = resp.data.children[0]
            if hasattr(table_block_data, "table") and table_block_data.table:
                cell_ids = table_block_data.table.cells or []
                self._fill_table_cells(doc_id, rows, col_count, cell_ids)

        except Exception as e:
            logger.error(f"表格创建异常: {e}")
            self._create_table_fallback(doc_id, rows)

    def _fill_table_cells(
        self, doc_id: str, rows: List[List[str]], col_count: int, cell_ids: List[str]
    ):
        """填充表格单元格内容"""
        for r_idx, row in enumerate(rows):
            for c_idx, cell_text in enumerate(row):
                if r_idx * col_count + c_idx >= len(cell_ids):
                    break

                cell_id = cell_ids[r_idx * col_count + c_idx]
                cell_content = _parse_inline_styles(cell_text)

                update_req = (
                    CreateDocumentBlockChildrenRequest.builder()
                    .document_id(doc_id)
                    .block_id(cell_id)
                    .request_body(
                        CreateDocumentBlockChildrenRequestBody.builder()
                        .children(
                            [Block.builder().block_type(2).text(cell_content).build()]
                        )
                        .index(-1)
                        .build()
                    )
                    .build()
                )

                for attempt in range(3):
                    try:
                        update_resp = (
                            self.client.docx.v1.document_block_children.create(
                                update_req
                            )
                        )
                        if update_resp.success():
                            break
                    except Exception:
                        time.sleep(0.5)
                time.sleep(0.05)

    def _create_table_fallback(self, doc_id: str, rows: List[List[str]]):
        """表格降级：转为文本格式"""
        fallback_blocks = []
        for row in rows:
            line = " | ".join(row)
            text_obj = _parse_inline_styles(line)
            fallback_blocks.append(Block.builder().block_type(2).text(text_obj).build())

        if fallback_blocks:
            for i in range(0, len(fallback_blocks), BATCH_SIZE):
                batch = fallback_blocks[i : i + BATCH_SIZE]
                self._create_blocks_batch(doc_id, batch)

    def _process_image_blocks(
        self, doc_id: str, image_blocks_info: List[tuple], created_block_ids: List[str]
    ):
        """处理图片块：上传图片并更新块"""
        from lark_oapi.api.drive.v1 import (
            UploadAllMediaRequest,
            UploadAllMediaRequestBody,
        )

        update_requests = []

        for block_index, image_path in image_blocks_info:
            try:
                if block_index >= len(created_block_ids):
                    continue
                image_block_id = created_block_ids[block_index]

                with open(image_path, "rb") as f:
                    upload_req = (
                        UploadAllMediaRequest.builder()
                        .request_body(
                            UploadAllMediaRequestBody.builder()
                            .file_name(os.path.basename(image_path))
                            .parent_type("docx_image")
                            .parent_node(image_block_id)
                            .size(os.path.getsize(image_path))
                            .file(f)
                            .build()
                        )
                        .build()
                    )

                    upload_resp = self.client.drive.v1.media.upload_all(upload_req)

                if not upload_resp.success():
                    logger.error(f"图片上传失败 [{image_path}]: {upload_resp.msg}")
                    continue

                file_token = upload_resp.data.file_token
                logger.info(f"图片上传成功: {os.path.basename(image_path)}")

                update_block = (
                    UpdateBlockRequest.builder()
                    .block_id(image_block_id)
                    .replace_image(
                        ReplaceImageRequest.builder().token(file_token).build()
                    )
                    .build()
                )

                update_requests.append(update_block)

            except Exception as e:
                logger.error(f"处理图片块失败 [{image_path}]: {e}")

        if update_requests:
            self._batch_update_blocks(doc_id, update_requests)
            logger.info(f"{len(update_requests)} 个图片块更新完成")

    def _batch_update_blocks(
        self, doc_id: str, update_requests: List[UpdateBlockRequest]
    ):
        """批量更新文档块"""
        batch_update_req = (
            BatchUpdateDocumentBlockRequest.builder()
            .document_id(doc_id)
            .request_body(
                BatchUpdateDocumentBlockRequestBody.builder()
                .requests(update_requests)
                .build()
            )
            .build()
        )

        batch_resp = self.client.docx.v1.document_block.batch_update(batch_update_req)
        if not batch_resp.success():
            raise Exception(f"批量更新块失败: {batch_resp.msg}")
