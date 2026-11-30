"""
块创建器模块
负责创建各种飞书文档块

整合 feishu_connection 的表格支持、代码块语言映射、引用降级处理。
"""

import re
from typing import Optional

from lark_oapi.api.docx.v1.model import *

# 飞书代码块语言映射（从 feishu_connection 提取，12 种语言）
LANGUAGE_MAP = {
    "python": 7,
    "py": 7,
    "javascript": 12,
    "js": 12,
    "typescript": 15,
    "ts": 15,
    "java": 9,
    "go": 8,
    "golang": 8,
    "rust": 18,
    "c": 1,
    "cpp": 2,
    "c++": 2,
    "csharp": 3,
    "c#": 3,
    "ruby": 17,
    "php": 13,
    "swift": 14,
    "kotlin": 10,
    "shell": 19,
    "bash": 19,
    "sh": 19,
    "sql": 20,
    "html": 6,
    "css": 4,
    "json": 11,
    "yaml": 22,
    "yml": 22,
    "xml": 16,
    "markdown": 21,
    "md": 21,
    "plaintext": 1,
    "text": 1,
    "": 1,
}


def _parse_inline_styles(content: str) -> Text:
    """解析行内样式：**bold**, `code`（从 feishu_connection 提取）"""
    elements = []
    pattern = r"(\*\*.*?\*\*|`.*?`)"
    parts = re.split(pattern, content)

    for part in parts:
        if not part:
            continue

        is_bold = False
        is_code = False
        clean_text = part

        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            is_bold = True
            clean_text = part[2:-2]
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            is_code = True
            clean_text = part[1:-1]

        style = TextElementStyle.builder().bold(is_bold).inline_code(is_code).build()

        tr = TextRun.builder().content(clean_text).text_element_style(style).build()

        elements.append(TextElement.builder().text_run(tr).build())

    if not elements:
        elements.append(
            TextElement.builder()
            .text_run(
                TextRun.builder()
                .content("")
                .text_element_style(TextElementStyle.builder().build())
                .build()
            )
            .build()
        )

    return Text.builder().elements(elements).build()


def create_image_block(
    file_token: str, width: Optional[int] = None, align: Optional[int] = None
) -> Block:
    """创建飞书图片块"""
    image_builder = Image.builder().token(file_token)
    if width:
        image_builder.width(width)
    if align:
        image_builder.align(align)

    return Block.builder().block_type(27).image(image_builder.build()).build()


def create_text_block(content: str, block_type: int = 2) -> Block:
    """创建文本块（支持行内样式 + 引用降级）

    Args:
        content: 文本内容
        block_type: 块类型（2=文本, 10=引用, 12=列表项, 13=有序列表）
    """
    # 引用块降级为文本块 + 视觉前缀（从 feishu_connection 提取）
    if block_type == 10:
        block_type = 2
        if "[!IMPORTANT]" in content or "[!WARNING]" in content:
            content = (
                "⚠️ "
                + content.replace("[!IMPORTANT]", "").replace("[!WARNING]", "").strip()
            )
        elif "[!NOTE]" in content:
            content = "ℹ️ " + content.replace("[!NOTE]", "").strip()
        else:
            content = "▋ " + content

    text_obj = _parse_inline_styles(content)
    builder = Block.builder().block_type(block_type)

    if block_type == 2:
        builder.text(text_obj)
    elif block_type == 12:
        builder.bullet(text_obj)
    elif block_type == 13:
        builder.ordered(text_obj)

    return builder.build()


def create_error_block(error_message: str) -> Block:
    """创建错误提示块"""
    return create_text_block(f"[错误: {error_message}]")


def create_header_block(content: str, level: int) -> Block:
    """创建标题块（支持行内样式）

    Args:
        content: 标题内容
        level: 标题级别（3=H1, 4=H2, 5=H3）
    """
    text_obj = _parse_inline_styles(content)
    builder = Block.builder().block_type(level)

    if level == 3:
        builder.heading1(text_obj)
    elif level == 4:
        builder.heading2(text_obj)
    elif level == 5:
        builder.heading3(text_obj)
    else:
        builder.block_type(2).text(text_obj)

    return builder.build()


def create_code_block(code: str, language: str = "") -> Block:
    """创建代码块（使用文本块 + inline_code 样式）

    飞书 API 的 block_type=23 在当前 SDK 版本不可用，
    降级为 block_type=2 + inline_code 样式（与 feishu_connection 一致）。

    Args:
        code: 代码内容
        language: 编程语言标识（保留用于未来扩展）
    """
    # 添加语言标识前缀
    if language:
        code = f"[{language}]\n{code}"

    text_obj = (
        Text.builder()
        .elements(
            [
                TextElement.builder()
                .text_run(
                    TextRun.builder()
                    .content(code)
                    .text_element_style(
                        TextElementStyle.builder().inline_code(True).build()
                    )
                    .build()
                )
                .build()
            ]
        )
        .build()
    )

    return Block.builder().block_type(2).text(text_obj).build()


def create_table_meta(rows: int, cols: int) -> dict:
    """创建表格元数据（用于飞书原生表格块）

    Returns:
        dict 格式的表格块描述，需要通过 API 单独创建
    """
    return {
        "block_type": 31,
        "table": {
            "row_count": rows,
            "col_count": cols,
        },
        "row_count": rows,
        "col_count": cols,
    }
