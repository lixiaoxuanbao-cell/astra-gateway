#!/usr/bin/env python3
"""
获取飞书文档原始内容
用于获取 v3.0 方案文档进行对比
"""
import sys
from pathlib import Path

# 添加项目根目录到 Python 路径
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lark_oapi as lark
from lark_oapi.api.docx.v1 import RawContentDocumentRequest, RawContentDocumentResponse
import os
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

def get_raw_document_content(document_id: str) -> str:
    """获取飞书文档的原始内容"""
    # 创建客户端
    app_id = os.getenv("FEISHU_APP_ID", "")
    app_secret = os.getenv("FEISHU_APP_SECRET", "")

    if not app_id or not app_secret:
        print("请设置 FEISHU_APP_ID 和 FEISHU_APP_SECRET 环境变量")
        return ""

    client = lark.Client.builder() \
        .app_id(app_id) \
        .app_secret(app_secret) \
        .build()

    # 构建请求
    request = RawContentDocumentRequest.builder() \
        .document_id(document_id) \
        .build()

    # 发起请求
    response: RawContentDocumentResponse = client.docx.v1.document.raw_content(request)

    if response.success():
        return response.data.content
    else:
        print(f"获取文档失败: {response.code} - {response.msg}")
        return ""

if __name__ == "__main__":
    doc_id = sys.argv[1] if len(sys.argv) > 1 else os.getenv("FEISHU_DOC_ID", "")
    if not doc_id:
        print("用法: python fetch_feishu_doc.py <doc_id> (或设置 FEISHU_DOC_ID 环境变量)")
        sys.exit(1)

    print(f"正在获取飞书文档内容 (ID: {doc_id})...")
    content = get_raw_document_content(doc_id)

    if content:
        print("\n" + "="*80)
        print("文档内容:")
        print("="*80)
        print(content)
        print("="*80)

        # 保存到文件
        output_file = Path(__file__).parent / "feishu_doc_v3.0.md"
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"\n文档已保存到: {output_file}")
