"""
Markdown → Feishu lark_md 适配器

将标准 Markdown 转换为飞书卡片 lark_md 兼容格式。
lark_md 不支持标题、列表、引用、代码块等，需要转换为等效的富文本表达。
"""

import re


def md_to_lark(text: str) -> str:
    """将标准 Markdown 转换为 lark_md 兼容格式"""
    lines = text.split("\n")
    result = []
    in_code_block = False
    code_lines = []

    for line in lines:
        # 代码块处理
        if line.strip().startswith("```"):
            if in_code_block:
                # 结束代码块 — 用灰色字体模拟
                code_content = "\n".join(code_lines)
                if code_content.strip():
                    result.append(f"`{code_content}`")
                code_lines = []
                in_code_block = False
            else:
                in_code_block = True
            continue

        if in_code_block:
            code_lines.append(line)
            continue

        # 水平线 → 空行（卡片自带 hr 元素）
        if re.match(r"^-{3,}$|^\*{3,}$|^_{3,}$", line.strip()):
            result.append("")
            continue

        # 标题 → 加粗
        header_match = re.match(r"^(#{1,6})\s+(.+)$", line)
        if header_match:
            content = header_match.group(2).strip()
            result.append(f"**{content}**")
            continue

        # 无序列表 → 圆点
        ul_match = re.match(r"^(\s*)[-*+]\s+(.+)$", line)
        if ul_match:
            indent = len(ul_match.group(1)) // 2
            prefix = "  " * indent + "• "
            result.append(f"{prefix}{ul_match.group(2)}")
            continue

        # 有序列表 → 保留数字，加点缩进
        ol_match = re.match(r"^(\s*)(\d+)[.)]\s+(.+)$", line)
        if ol_match:
            indent = len(ol_match.group(1)) // 2
            prefix = "  " * indent
            result.append(f"{prefix}{ol_match.group(2)}. {ol_match.group(3)}")
            continue

        # 引用 → 竖线前缀 + 灰色
        quote_match = re.match(r"^>\s*(.*)$", line)
        if quote_match:
            content = quote_match.group(1)
            if content:
                result.append(f"│ *{content}*")
            else:
                result.append("│")
            continue

        # 普通行直接保留
        result.append(line)

    # 未闭合的代码块
    if in_code_block and code_lines:
        result.append(f"`{''.join(code_lines)}`")

    return "\n".join(result)


def build_card_elements(content: str) -> list:
    """将 lark_md 内容构建为卡片 elements 数组

    智能分段：遇到空行时分割为多个 div 元素，
    提升视觉层次感。
    """
    adapted = md_to_lark(content)
    sections = re.split(r"\n{2,}", adapted)

    elements = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        elements.append(
            {
                "tag": "div",
                "text": {
                    "content": section,
                    "tag": "lark_md",
                },
            }
        )

    if not elements:
        elements.append(
            {
                "tag": "div",
                "text": {
                    "content": adapted or content,
                    "tag": "lark_md",
                },
            }
        )

    return elements
