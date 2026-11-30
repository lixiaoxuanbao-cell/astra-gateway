"""
Markdown 解析器
负责解析 Markdown 文本为飞书文档块

整合 feishu_connection 的表格解析、代码块语言映射、引用降级处理。
"""

import logging
import re
from pathlib import Path
from typing import List, Optional

import lark_oapi as lark
from lark_oapi.api.docx.v1.model import Block

from ..creator.block_creator import (
    create_code_block,
    create_error_block,
    create_header_block,
    create_table_meta,
    create_text_block,
)
from ..parser.image_handler import is_image_line, parse_image

logger = logging.getLogger(__name__)


class MarkdownParser:
    """
    Markdown 解析器（增强版）
    支持：标题、文本、图片、列表、有序列表、引用、代码块（语言映射）、
          表格（飞书原生）、分隔线、行内样式
    """

    def __init__(self, client: lark.Client, base_path: Optional[str] = None):
        self.client = client
        self.base_path = Path(base_path) if base_path else Path.cwd()
        self.blocks: List = []

        # 代码块状态机
        self.in_code_block = False
        self.code_content = []
        self.code_language = ""

        # 表格状态机（从 feishu_connection 提取）
        self.in_table = False
        self.table_lines = []

    def parse(self, md_text: str) -> List:
        """解析 Markdown 文本，返回飞书文档块列表"""
        self.blocks = []
        lines = md_text.split("\n")

        for line in lines:
            self._process_line(line)

        # 刷新剩余状态
        if self.in_code_block:
            self._flush_code_block()
        if self.in_table:
            self._flush_table()

        return self.blocks

    def _process_line(self, line: str):
        """处理单行 Markdown"""

        # 1. 处理代码块
        if line.strip().startswith("```"):
            if self.in_code_block:
                self._flush_code_block()
            else:
                # 如果在表格中，先刷新表格
                if self.in_table:
                    self._flush_table()
                self.in_code_block = True
                self.code_language = line.strip()[3:].strip()
            return

        if self.in_code_block:
            self.code_content.append(line)
            return

        # 2. 处理表格（从 feishu_connection 提取）
        if line.strip().startswith("|"):
            if not self.in_table:
                self.in_table = True
            self.table_lines.append(line.strip())
            return
        else:
            if self.in_table:
                self._flush_table()

        # 3. 处理图片
        if is_image_line(line):
            self._handle_image(line)
            return

        # 4. 处理 YAML frontmatter 分隔符（文档开头的 ---）
        if line.strip() == "---":
            from lark_oapi.api.docx.v1.model import Divider

            self.blocks.append(
                Block.builder()
                .block_type(22)
                .divider(Divider.builder().build())
                .build()
            )
            return

        # 5. 处理标题
        if line.startswith("# "):
            self.blocks.append(create_header_block(line[2:], 3))
        elif line.startswith("## "):
            self.blocks.append(create_header_block(line[3:], 4))
        elif line.startswith("### "):
            self.blocks.append(create_header_block(line[4:], 5))

        # 6. 处理有序列表
        elif re.match(r"^\s*\d+\.\s+", line):
            content = re.sub(r"^\s*\d+\.\s+", "", line)
            self.blocks.append(create_text_block(content, 13))

        # 7. 处理无序列表
        elif line.strip().startswith(("- ", "* ")):
            content = line.strip()[2:]
            self.blocks.append(create_text_block(content, 12))

        # 8. 处理引用（增强：支持 GitHub 风格 admonitions）
        elif line.strip().startswith("> "):
            content = line.strip()[2:]
            self.blocks.append(create_text_block(content, 10))

        # 9. 空行跳过
        elif not line.strip():
            return

        # 10. 普通文本
        else:
            self.blocks.append(create_text_block(line))

    def _handle_image(self, line: str):
        """处理图片（延迟上传模式）"""
        image_info = parse_image(line)
        if not image_info:
            return

        try:
            if image_info["type"] == "local":
                image_path = self.base_path / image_info["url"]
                if not image_path.exists():
                    raise FileNotFoundError(f"图片文件不存在: {image_path}")
                final_path = str(image_path)
            else:
                logger.warning(f"暂不支持远程图片: {image_info['url']}")
                self.blocks.append(
                    create_error_block(f"暂不支持远程图片: {image_info['url']}")
                )
                return

            from lark_oapi.api.docx.v1.model import Image

            image_block = (
                Block.builder().block_type(27).image(Image.builder().build()).build()
            )
            image_block._image_path = final_path
            self.blocks.append(image_block)
            logger.info(f"图片块创建: {image_info['url']}")

        except Exception as e:
            logger.error(f"图片处理失败: {image_info['url']}, 错误: {e}")
            self.blocks.append(create_error_block(f"图片加载失败: {image_info['url']}"))

    def _flush_code_block(self):
        """刷新代码块（使用飞书原生代码块 + 语言映射）"""
        if not self.code_content:
            self.in_code_block = False
            self.code_language = ""
            return

        full_code = "\n".join(self.code_content)
        self.blocks.append(create_code_block(full_code, self.code_language))

        self.in_code_block = False
        self.code_content = []
        self.code_language = ""

    def _flush_table(self):
        """刷新表格（从 feishu_connection 提取，飞书原生表格块）

        表格通过 create_table_meta 生成元数据，
        实际创建由 document_creator 通过 API 完成。
        """
        if not self.table_lines:
            self.in_table = False
            return

        # 解析表格内容
        rows = []
        for line in self.table_lines:
            # 去掉首尾的 |
            cells = [c.strip() for c in line.strip("|").split("|")]
            # 跳过分隔行（如 |---|---|---| 或 |:---|:---|）
            if cells and all(
                re.match(r"^[-:]+$", c.strip()) for c in cells if c.strip()
            ):
                continue
            if cells:
                rows.append(cells)

        if not rows:
            self.in_table = False
            self.table_lines = []
            return

        # 确保所有行列数一致
        max_cols = max(len(row) for row in rows)
        for row in rows:
            while len(row) < max_cols:
                row.append("")

        # 创建表格元数据块（标记为特殊类型，document_creator 会识别并处理）
        table_meta = create_table_meta(len(rows), max_cols)
        table_meta["_table_data"] = rows  # 附加解析后的数据

        self.blocks.append(table_meta)

        self.in_table = False
        self.table_lines = []
