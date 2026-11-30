"""
图片处理模块
负责解析 Markdown 图片语法并处理图片
"""

import re
from typing import Dict, Optional


def parse_image(line: str) -> Optional[Dict]:
    """
    解析 Markdown 图片语法：![alt](url)

    Args:
        line: Markdown 行文本

    Returns:
        图片信息字典，包含 alt、url、type
        如果不是图片语法则返回 None

    Example:
        >>> parse_image("![测试](./test.png)")
        {'alt': '测试', 'url': './test.png', 'type': 'local'}

        >>> parse_image("![远程](https://example.com/img.jpg)")
        {'alt': '远程', 'url': 'https://example.com/img.jpg', 'type': 'remote'}
    """
    pattern = r"!\[(.*?)\]\((.*?)\)"
    match = re.match(pattern, line.strip())

    if match:
        url = match.group(2)
        return {
            "alt": match.group(1),
            "url": url,
            "type": "remote" if url.startswith(("http://", "https://")) else "local",
        }

    return None


def is_image_line(line: str) -> bool:
    """
    判断是否为图片行

    Args:
        line: Markdown 行文本

    Returns:
        是否为图片语法
    """
    return parse_image(line) is not None
