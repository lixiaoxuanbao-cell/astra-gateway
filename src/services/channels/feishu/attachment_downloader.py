"""
飞书附件下载服务

负责从飞书 Lark API 下载消息附件（图片、文件、音频、视频）并存储到本地文件系统。
支持去重检查（跳过已存在的文件）和指数退避重试（1s→2s→4s）。

目录结构：
    {base_dir}/
    ├── images/{YYYYMMDD}/    # 图片
    ├── files/{YYYYMMDD}/     # 文件
    ├── audio/{YYYYMMDD}/     # 音频
    └── video/{YYYYMMDD}/     # 视频
"""

import hashlib
import logging
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

# Lark SDK 可选导入（测试环境可能不可用）
try:
    from lark_oapi.api.im.v1 import GetMessageResourceRequest

    _HAS_LARK_REQUEST = True
except ImportError:
    GetMessageResourceRequest = None
    _HAS_LARK_REQUEST = False

from src.services.channels.base.channel_adapter import Attachment

logger = logging.getLogger(__name__)

# 附件类型 -> 存储子目录名
_TYPE_DIR_MAP: Dict[str, str] = {
    "image": "images",
    "file": "files",
    "audio": "audio",
    "video": "video",
}

# 重试配置
_MAX_RETRIES = 3
_BASE_BACKOFF_SECONDS = 1  # 指数退避基数：1s → 2s → 4s


class AttachmentDownloader:
    """
    飞书附件下载器

    通过 Lark SDK 客户端从飞书 API 下载消息附件，
    按类型和日期组织存储到本地文件系统。

    特性：
    - 去重：下载前检查本地文件是否已存在，存在则跳过
    - 重试：3 次指数退避重试（1s→2s→4s），全部失败后记录错误不抛异常
    - 不可变：不修改传入的 Attachment 对象

    参数：
        lark_client: 飞书 Lark SDK 客户端实例
        base_dir: 附件存储根目录路径（字符串）
    """

    def __init__(self, lark_client, base_dir: str) -> None:
        self._lark_client = lark_client
        self._base_dir = Path(base_dir)

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------

    def download_single(
        self,
        attachment: Attachment,
        message_id: str,
        bot_name: str,
    ) -> Optional[str]:
        """
        下载单个附件（带去重 + 重试）

        参数：
            attachment: 附件数据对象
            message_id: 飞书消息 ID
            bot_name: Bot 名称（预留多 Bot 场景）

        返回：
            本地文件路径字符串；失败返回 None
        """
        # 1) 去重检查：如果本地已存在则直接返回
        existing_path = self._find_existing_file(attachment.file_key)
        if existing_path is not None:
            logger.info(
                "附件已存在，跳过下载: file_key=%s, path=%s",
                attachment.file_key,
                existing_path,
            )
            return str(existing_path)

        # 2) 带重试的下载
        return self._download_with_retry(attachment, message_id, bot_name)

    def download_attachments(
        self,
        attachments: List[Attachment],
        message_id: str,
        bot_name: str,
    ) -> List[Dict]:
        """
        批量下载附件

        参数：
            attachments: 附件列表
            message_id: 飞书消息 ID
            bot_name: Bot 名称

        返回：
            字典列表，每项包含 file_key / file_type / filename / local_path / status
        """
        results: List[Dict] = []
        for attachment in attachments:
            local_path = self.download_single(
                attachment=attachment,
                message_id=message_id,
                bot_name=bot_name,
            )
            status = "ok" if local_path else "failed"
            results.append(
                {
                    "file_key": attachment.file_key,
                    "file_type": attachment.file_type,
                    "filename": attachment.filename,
                    "local_path": local_path,
                    "status": status,
                }
            )
        return results

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _find_existing_file(self, file_key: str) -> Optional[Path]:
        """
        去重检查：在 base_dir 下搜索是否已存在包含 file_key 唯一标识的文件

        使用 file_key 的 UUID 段作为匹配特征（与 _resolve_local_path 的命名规则一致）。
        注意：不能用 file_key[:8]，因为飞书图片 file_key 前缀全部相同（img_v3_0）。

        参数：
            file_key: 附件的唯一标识

        返回：
            已存在的文件路径；不存在返回 None
        """
        if not self._base_dir.exists():
            return None

        unique_key = self._extract_unique_key(file_key)
        # 在所有子目录中搜索匹配的文件
        for match in self._base_dir.rglob(f"*_{unique_key}_*"):
            if match.is_file() and match.stat().st_size > 0:
                return match
        return None

    def _download_with_retry(
        self,
        attachment: Attachment,
        message_id: str,
        bot_name: str,
    ) -> Optional[str]:
        """
        带指数退避重试的下载逻辑

        重试策略：最多 3 次，间隔 1s→2s→4s。
        全部失败后记录错误日志，返回 None（不抛异常，不阻塞消息处理）。

        参数：
            attachment: 附件数据对象
            message_id: 飞书消息 ID
            bot_name: Bot 名称

        返回：
            本地文件路径字符串；全部重试失败返回 None
        """
        last_error: Optional[Exception] = None

        for attempt in range(_MAX_RETRIES):
            try:
                return self._do_download(attachment, message_id)
            except Exception as e:
                last_error = e
                if attempt < _MAX_RETRIES - 1:
                    wait = _BASE_BACKOFF_SECONDS * (2**attempt)
                    logger.warning(
                        "附件下载失败 (第%d/%d次), %ds后重试: file_key=%s, error=%s",
                        attempt + 1,
                        _MAX_RETRIES,
                        wait,
                        attachment.file_key,
                        e,
                    )
                    time.sleep(wait)

        # 全部重试失败
        logger.error(
            "附件下载最终失败 (%d次重试均失败): file_key=%s, filename=%s, bot=%s, error=%s",
            _MAX_RETRIES,
            attachment.file_key,
            attachment.filename,
            bot_name,
            last_error,
        )
        return None

    def _do_download(self, attachment: Attachment, message_id: str) -> str:
        """
        执行单次下载（不含重试逻辑）

        成功返回本地路径字符串，失败抛出异常（由调用方处理重试）。

        参数：
            attachment: 附件数据对象
            message_id: 飞书消息 ID

        返回：
            本地文件路径字符串

        抛出：
            RuntimeError: API 调用失败
            Exception: 其他 IO / 网络异常
        """
        # 1) 调用飞书 API 获取资源
        request = self._build_request(
            message_id=message_id,
            file_key=attachment.file_key,
            file_type=attachment.file_type,
        )
        response = self._lark_client.im.v1.message_resource.get(request)

        # 2) 校验 API 响应
        if not response.success():
            raise RuntimeError(
                f"飞书 API 返回错误: code={getattr(response, 'code', 'unknown')}, "
                f"msg={getattr(response, 'msg', 'unknown')}"
            )

        # 3) 读取文件二进制内容
        content = (
            response.file.read() if hasattr(response.file, "read") else response.file
        )

        # 4) 确定存储路径并创建目录
        file_path = self._resolve_local_path(
            file_type=attachment.file_type,
            filename=attachment.filename,
            file_key=attachment.file_key,
        )
        file_path.parent.mkdir(parents=True, exist_ok=True)

        # 5) 写入本地文件
        with open(file_path, "wb") as f:
            f.write(content)

        logger.info("附件下载完成: %s", file_path)
        return str(file_path)

    # 飞书 GetMessageResource API 只接受 "image" 和 "file"
    _API_TYPE_MAP = {"image": "image", "file": "file", "audio": "file", "video": "file"}

    @staticmethod
    def _build_request(message_id: str, file_key: str, file_type: str):
        """构建飞书 GetMessageResource 请求对象"""
        # 映射为飞书 API 实际接受的 type 值
        api_type = AttachmentDownloader._API_TYPE_MAP.get(file_type, "file")
        if _HAS_LARK_REQUEST:
            return (
                GetMessageResourceRequest.builder()
                .message_id(message_id)
                .file_key(file_key)
                .type(api_type)
                .build()
            )
        # 测试环境兼容：mock 客户端对入参无要求
        return {
            "message_id": message_id,
            "file_key": file_key,
            "type": api_type,
        }

    def _resolve_local_path(self, file_type: str, filename: str, file_key: str) -> Path:
        """
        计算附件的本地存储路径

        路径格式: {base_dir}/{type_dir}/{YYYYMMDD}/{timestamp}_{unique_key}_{filename}
        """
        dir_name = _TYPE_DIR_MAP.get(file_type, "other")
        today_str = datetime.now().strftime("%Y%m%d")
        timestamp = datetime.now().strftime("%H%M%S")
        clean_name = self._sanitize_filename(filename)
        unique_key = self._extract_unique_key(file_key)
        safe_filename = f"{timestamp}_{unique_key}_{clean_name}"
        return self._base_dir / dir_name / today_str / safe_filename

    @staticmethod
    def _extract_unique_key(file_key: str) -> str:
        """从 file_key 中提取唯一标识段

        飞书 file_key 格式: img_v3_02vv_UUID 或 file_v3_xxx_UUID
        前缀部分（如 img_v3_0）对所有同类型文件相同，不具唯一性。
        取最后一个下划线后的 UUID 段前 8 位作为唯一标识。
        """
        parts = file_key.rsplit("_", 1)
        if len(parts) == 2 and len(parts[1]) >= 8:
            return parts[1][:8]
        # fallback: 用 md5 哈希保证唯一性
        return hashlib.md5(file_key.encode()).hexdigest()[:12]

    @staticmethod
    def _sanitize_filename(filename: str) -> str:
        """清理文件名，移除不安全字符"""
        unsafe_chars = ["/", "\\", ":", "*", "?", '"', "<", ">", "|"]
        safe_name = filename
        for char in unsafe_chars:
            safe_name = safe_name.replace(char, "_")
        return safe_name

    def cleanup_old_attachments(self, days: int = 30) -> int:
        """
        清理超过指定天数的附件

        遍历 base_dir 下所有类型子目录中的日期目录（YYYYMMDD 格式），
        删除超过 days 天的目录。

        参数：
            days: 保留天数，默认30天

        返回：
            删除的目录数量
        """
        if not self._base_dir.exists():
            return 0

        cutoff_date = datetime.now() - timedelta(days=days)
        deleted_count = 0

        # 遍历所有类型子目录（images/files/audio/video/other）
        for type_dir in self._base_dir.iterdir():
            if not type_dir.is_dir():
                continue

            # 遍历类型子目录下的日期目录
            for date_dir in type_dir.iterdir():
                if not date_dir.is_dir():
                    continue

                try:
                    dir_date = datetime.strptime(date_dir.name, "%Y%m%d")
                    if dir_date < cutoff_date:
                        shutil.rmtree(date_dir)
                        deleted_count += 1
                        logger.info("已删除过期附件目录: %s", date_dir)
                except ValueError:
                    # 不是日期格式的目录，跳过
                    continue

        logger.info("附件清理完成: 共删除 %d 个目录", deleted_count)
        return deleted_count
