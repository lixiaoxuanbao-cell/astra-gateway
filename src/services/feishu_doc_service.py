"""
本地 Markdown → 飞书文档镜像服务

定位：本地 md 是唯一事实来源，飞书文档只是移动端阅读的只读镜像。
核心承诺：同一本地文件始终映射同一飞书文档 —— 首次创建，
之后原地重写（清空子块 + 重新填充，链接稳定不变）。

职责划分：
- md→飞书块转换/建表/图片上传：复用 channels.feishu.converter（DocumentCreator）
- 本服务只负责：文件↔文档映射（data/md_doc_map.json）+ 创建/重写编排 + 失败重建

权限矩阵（2026-08-24 实测，应用 <FEISHU_APP_ID>）：
- 创建文档 / 写内容块                        ✅ 已有权限
- 列子块 / 批量删除子块 / 改标题（原地重写）  待实测（失败自动降级重建，链接会变并告警）
- 列云空间/删除文档/移入文件夹（drive API）   ❌ 需开通 drive:drive（待用户授权）
"""

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

DEFAULT_MAP_FILE = "data/md_doc_map.json"


class FeishuDocError(Exception):
    """飞书文档镜像错误（携带上层可处理的语义信息）"""


class FeishuDocService:
    """飞书文档镜像服务：文件↔文档映射 + 创建/原地更新编排"""

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        map_file: Optional[str] = None,
        folder_token: Optional[str] = None,
    ) -> None:
        from .channels.feishu.converter.creator.document_creator import (
            DocumentCreator,
        )

        self._creator = DocumentCreator(app_id, app_secret)
        self._map_file = Path(map_file or DEFAULT_MAP_FILE)
        # 新建文档归档文件夹（空 = 云空间根目录）
        self._folder_token = folder_token or os.getenv("FEISHU_DOC_FOLDER_TOKEN", "")
        self._map: Dict[str, Dict[str, Any]] = self._load_map()

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------

    def sync_content(
        self, file_key: str, title: str, md_content: str
    ) -> Dict[str, Any]:
        """同步 md 内容到飞书文档（首次创建，之后原地重写，链接不变）。

        file_key: 映射键（约定为本地绝对路径，仅作 key 使用，不要求可读）。
        返回 {"doc_id", "url", "created", "link_stable"}。
        """
        key = str(file_key).strip()
        if not key:
            raise FeishuDocError("file_key 不能为空")
        title = (title or Path(key).stem or "Markdown 文档")[:100]

        entry = self._map.get(key)
        created = False
        link_stable = True

        if entry and entry.get("doc_id"):
            doc_id = entry["doc_id"]
            try:
                url = self._creator.rewrite_from_markdown(doc_id, md_content, title)
            except Exception as exc:
                # 原地重写失败（文档被删/权限缺失）→ 降级重建，链接变更需如实上报
                logger.warning("原地重写失败，降级重建文档: %s %s", doc_id, exc)
                url = self._creator.create_from_markdown(
                    md_content=md_content,
                    title=title,
                    folder_token=self._folder_token,
                )
                doc_id = url.rsplit("/", 1)[-1]
                created = True
                link_stable = False
        else:
            url = self._creator.create_from_markdown(
                md_content=md_content,
                title=title,
                folder_token=self._folder_token,
            )
            doc_id = url.rsplit("/", 1)[-1]
            created = True

        self._save_map_entry(key, doc_id, title)
        logger.info(
            "md→飞书文档完成: %s -> %s (created=%s)",
            key,
            doc_id,
            created,
        )
        return {
            "doc_id": doc_id,
            "url": url,
            "created": created,
            "link_stable": link_stable,
        }

    # ------------------------------------------------------------------
    # 内部：映射存储（不可变更新 + 原子写）
    # ------------------------------------------------------------------

    def _load_map(self) -> Dict[str, Dict[str, Any]]:
        if not self._map_file.exists():
            return {}
        try:
            return json.loads(self._map_file.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("文档映射文件损坏，重建: %s %s", self._map_file, exc)
            return {}

    def _save_map_entry(self, key: str, doc_id: str, title: str) -> None:
        new_map = dict(self._map)
        new_map[key] = {
            "doc_id": doc_id,
            "title": title,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._map = new_map
        try:
            self._map_file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self._map_file.parent), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(new_map, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self._map_file)
            except Exception:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
        except Exception as exc:
            # 映射持久化失败不阻断本次同步，但下次会重建文档，必须告警
            logger.error("文档映射持久化失败: %s %s", self._map_file, exc)
