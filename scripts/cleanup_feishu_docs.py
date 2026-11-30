#!/usr/bin/env python3
"""
飞书文档清理脚本：历史清理 + 定期清理

背景：本地项目 md 是唯一事实来源，飞书文档只是移动端阅读镜像。
旧行为（每次发送新建文档）在云空间根目录积累了大量历史文档。

用法：
  # 查看清单（默认，无副作用）
  python scripts/cleanup_feishu_docs.py

  # 一次性历史清理：删除根目录全部 astra 创建的文档（Astra 文件夹不动）
  python scripts/cleanup_feishu_docs.py --delete-root --yes

  # 定期清理：删除 Astra 文件夹中已无本地映射的文档（建议每周 cron）
  python scripts/cleanup_feishu_docs.py --prune-folder --yes

凭证：环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET。
"""

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

FEISHU_BASE = "https://open.feishu.cn/open-apis"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
MAP_FILE = PROJECT_ROOT / "data" / "md_doc_map.json"


def _load_env() -> None:
    """从 .env 补充环境变量（脚本常在容器外执行）"""
    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v)


def _token(app_id: str, app_secret: str) -> str:
    body = json.dumps(
        {"app_id": app_id, "app_secret": app_secret}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{FEISHU_BASE}/auth/v3/tenant_access_token/internal",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    if d.get("code") != 0:
        raise SystemExit(f"获取 token 失败: {d.get('msg')}")
    return d["tenant_access_token"]


def _request(token: str, method: str, path: str) -> dict:
    req = urllib.request.Request(
        f"{FEISHU_BASE}{path}",
        headers={"Authorization": f"Bearer {token}"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def list_docs(token: str, folder_token: str = "") -> list:
    """列出指定文件夹（空 = 根目录）全部 docx 文档"""
    files, page_token = [], ""
    while True:
        url = (
            f"/drive/v1/files?page_size=200"
            f"&folder_token={folder_token}&order_by=EditedTime&direction=ASC"
        )
        if page_token:
            url += f"&page_token={page_token}"
        d = _request(token, "GET", url)
        if d.get("code") != 0:
            raise SystemExit(f"列文件失败: {d.get('code')} {d.get('msg')}")
        data = d.get("data", {})
        files.extend(
            f for f in data.get("files", []) if f.get("type") == "docx"
        )
        page_token = data.get("page_token", "")
        if not data.get("has_more") or not page_token:
            return files


def delete_doc(token: str, file_token: str) -> bool:
    d = _request(
        token, "DELETE", f"/drive/v1/files/{file_token}?type=docx"
    )
    return d.get("code") == 0


def mapped_doc_ids() -> set:
    """本地映射中仍在使用的 doc_id（不可删除）"""
    if not MAP_FILE.exists():
        return set()
    try:
        return {
            v.get("doc_id")
            for v in json.loads(MAP_FILE.read_text()).values()
            if v.get("doc_id")
        }
    except Exception:
        return set()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--delete-root",
        action="store_true",
        help="删除根目录全部历史文档（Astra 文件夹不动）",
    )
    parser.add_argument(
        "--prune-folder",
        action="store_true",
        help="删除 Astra 文件夹中无本地映射的文档",
    )
    parser.add_argument(
        "--yes", action="store_true", help="确认执行删除（否则仅列清单）"
    )
    args = parser.parse_args()

    _load_env()
    app_id = os.getenv("FEISHU_APP_ID", "")
    app_secret = os.getenv("FEISHU_APP_SECRET", "")
    if not app_id or not app_secret:
        raise SystemExit("缺少 FEISHU_APP_ID / FEISHU_APP_SECRET 环境变量")

    folder_token = os.getenv("FEISHU_DOC_FOLDER_TOKEN", "")
    token = _token(app_id, app_secret)
    keep = mapped_doc_ids()

    root_docs = list_docs(token, "")
    folder_docs = list_docs(token, folder_token) if folder_token else []

    print(f"根目录历史文档: {len(root_docs)} 个")
    print(f"Astra 文件夹文档: {len(folder_docs)} 个（映射在用 {len(keep)}）")

    if args.delete_root:
        if not args.yes:
            print("\n[dry-run] 将删除根目录全部文档，加 --yes 执行")
            for f in root_docs:
                print(f"  {f.get('name', '')} | {f.get('token', '')}")
            return
        ok = sum(delete_doc(token, f["token"]) for f in root_docs)
        print(f"根目录清理完成: {ok}/{len(root_docs)}")

    if args.prune_folder:
        orphans = [
            f for f in folder_docs if f.get("token") not in keep
        ]
        print(f"\nAstra 文件夹孤儿文档: {len(orphans)} 个")
        if not args.yes:
            for f in orphans:
                print(f"  [dry-run] {f.get('name', '')} | {f.get('token', '')}")
            return
        ok = sum(delete_doc(token, f["token"]) for f in orphans)
        print(f"文件夹清理完成: {ok}/{len(orphans)}")

    if not args.delete_root and not args.prune_folder:
        print("\n根目录文档清单（待历史清理）:")
        for f in root_docs:
            print(f"  {f.get('name', '')} | {f.get('token', '')}")
        orphans = [
            f for f in folder_docs if f.get("token") not in keep
        ]
        if orphans:
            print("\nAstra 文件夹孤儿文档（待定期清理）:")
            for f in orphans:
                print(f"  {f.get('name', '')} | {f.get('token', '')}")


if __name__ == "__main__":
    main()
