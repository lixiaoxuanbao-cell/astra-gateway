"""
飞书 API 客户端 — 媒体 API

上传和发送图片、文件、音频、视频。
依赖 TokenManager 提供的基础设施。
"""

import json
import logging
import mimetypes
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from lark_oapi.api.im.v1 import (
    CreateFileRequest,
    CreateFileRequestBody,
    CreateImageRequest,
    CreateImageRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
)

from .utils.retry import retry

logger = logging.getLogger(__name__)

# ffprobe/ffmpeg 探测超时（秒）
_PROBE_TIMEOUT_SECONDS = 30
_THUMBNAIL_TIMEOUT_SECONDS = 60
# 自动封面缩放宽度（px），等比缩放
_THUMBNAIL_WIDTH = 480


def _probe_video_duration_ms(video_path: Path) -> Optional[int]:
    """ffprobe 探测视频时长（毫秒）；ffprobe 不可用或失败返回 None（不阻断发送）"""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT_SECONDS,
            check=True,
        )
        return int(float(result.stdout.strip()) * 1000)
    except (subprocess.SubprocessError, ValueError, OSError) as e:
        logger.warning(f"ffprobe 探测视频时长失败: {e}")
        return None


def _extract_video_thumbnail(video_path: Path) -> Optional[str]:
    """ffmpeg 抽取视频首帧为临时 jpg；ffmpeg 不可用或失败返回 None。

    返回的临时文件由调用方负责删除。
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    tmp = tempfile.NamedTemporaryFile(
        prefix="feishu_thumb_", suffix=".jpg", delete=False
    )
    tmp.close()
    try:
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(video_path),
                "-vframes",
                "1",
                "-vf",
                f"scale={_THUMBNAIL_WIDTH}:-2",
                tmp.name,
            ],
            capture_output=True,
            timeout=_THUMBNAIL_TIMEOUT_SECONDS,
            check=True,
        )
        if Path(tmp.name).stat().st_size == 0:
            return None
        return tmp.name
    except (subprocess.SubprocessError, OSError) as e:
        logger.warning(f"ffmpeg 抽取视频封面失败: {e}")
        Path(tmp.name).unlink(missing_ok=True)
        return None


class MediaApi:
    """
    飞书媒体发送 API

    通过组合持有 TokenManager 实例来访问基础设施。
    """

    def __init__(self, token_manager):
        self._tm = token_manager

    @retry(max_attempts=3)
    def send_image(
        self,
        image_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        """发送图片消息"""
        receive_id_type, receive_id = self._tm.resolve_receiver(chat_id, open_id)
        if not receive_id:
            logger.error("没有可用的 chat_id 或 open_id")
            return None

        self._tm.rate_limiter.wait()

        path = Path(image_path)
        if not path.exists():
            logger.error(f"图片文件不存在: {image_path}")
            return None

        with self._tm.lock:
            upload_req = (
                CreateImageRequest.builder()
                .request_body(
                    CreateImageRequestBody.builder()
                    .image_type("message")
                    .image(open(path, "rb"))
                    .build()
                )
                .build()
            )
            upload_resp = self._tm.client.im.v1.image.create(upload_req)

        if not upload_resp.success():
            logger.error(f"上传图片失败: {upload_resp.code} - {upload_resp.msg}")
            return None

        image_key = upload_resp.data.image_key

        with self._tm.lock:
            request = (
                CreateMessageRequest.builder()
                .receive_id_type(receive_id_type)
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(receive_id)
                    .msg_type("image")
                    .content(json.dumps({"image_key": image_key}))
                    .build()
                )
                .build()
            )
            response = self._tm.client.im.v1.message.create(request)

        if not response.success():
            logger.error(f"发送图片失败: {response.code} - {response.msg}")
            return None

        platform_id = response.data.message_id
        logger.info(f"图片已发送 ({receive_id_type}): {platform_id}")
        return platform_id

    @retry(max_attempts=3)
    def send_file(
        self,
        file_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        """发送文件消息"""
        receive_id_type, receive_id = self._tm.resolve_receiver(chat_id, open_id)
        if not receive_id:
            logger.error("没有可用的 chat_id 或 open_id")
            return None

        self._tm.rate_limiter.wait()

        path = Path(file_path)
        if not path.exists():
            logger.error(f"文件不存在: {file_path}")
            return None

        mime_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        file_type = "stream"
        if mime_type.startswith("audio/"):
            file_type = "opus"
        elif mime_type == "application/pdf":
            file_type = "pdf"
        elif mime_type.startswith("application/vnd"):
            file_type = "doc"

        with self._tm.lock:
            upload_req = (
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type(file_type)
                    .file_name(path.name)
                    .file(open(path, "rb"))
                    .build()
                )
                .build()
            )
            upload_resp = self._tm.client.im.v1.file.create(upload_req)

        if not upload_resp.success():
            logger.error(f"上传文件失败: {upload_resp.code} - {upload_resp.msg}")
            return None

        file_key = upload_resp.data.file_key

        with self._tm.lock:
            request = (
                CreateMessageRequest.builder()
                .receive_id_type(receive_id_type)
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(receive_id)
                    .msg_type("file")
                    .content(json.dumps({"file_key": file_key}))
                    .build()
                )
                .build()
            )
            response = self._tm.client.im.v1.message.create(request)

        if not response.success():
            logger.error(f"发送文件失败: {response.code} - {response.msg}")
            return None

        platform_id = response.data.message_id
        logger.info(f"文件已发送 ({receive_id_type}): {platform_id}")
        return platform_id

    @retry(max_attempts=3)
    def send_audio(
        self,
        audio_path: str,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> Optional[str]:
        """发送音频消息，返回平台 message_id（失败返回 None）"""
        receive_id_type, receive_id = self._tm.resolve_receiver(chat_id, open_id)
        if not receive_id:
            logger.error("没有可用的 chat_id 或 open_id")
            return None

        path = Path(audio_path)
        if not path.exists():
            logger.error(f"音频文件不存在: {audio_path}")
            return None

        with self._tm.lock:
            upload_req = (
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type("opus")
                    .file_name(path.name)
                    .file(open(path, "rb"))
                    .build()
                )
                .build()
            )
            upload_resp = self._tm.client.im.v1.file.create(upload_req)

        if not upload_resp.success():
            logger.error(f"上传音频失败: {upload_resp.code} - {upload_resp.msg}")
            return None

        file_key = upload_resp.data.file_key

        with self._tm.lock:
            request = (
                CreateMessageRequest.builder()
                .receive_id_type(receive_id_type)
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(receive_id)
                    .msg_type("audio")
                    .content(json.dumps({"file_key": file_key}))
                    .build()
                )
                .build()
            )
            response = self._tm.client.im.v1.message.create(request)

        if not response.success():
            logger.error(f"发送音频失败: {response.code} - {response.msg}")
            return None

        platform_id = response.data.message_id
        logger.info(f"音频已发送 ({receive_id_type}): {platform_id}")
        return platform_id

    @retry(max_attempts=3)
    def send_video(
        self,
        video_path: str,
        thumbnail_path: Optional[str] = None,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> Optional[str]:
        """发送视频消息，返回平台 message_id（失败返回 None）

        官方规范（im/v1/files 上传 + msg_type=media）：
        - 视频经 /im/v1/files 上传（file_type=mp4），可携带 duration（毫秒）
        - content 需 file_key + image_key（封面经 /im/v1/images 上传）

        封面策略：显式 thumbnail_path 优先；未提供时用 ffmpeg 自动抽取首帧；
        两者均不可用时降级为无封面发送（记 warning，不阻断）。
        duration 策略：显式 duration_ms 优先；未提供时用 ffprobe 自动探测。
        """
        receive_id_type, receive_id = self._tm.resolve_receiver(chat_id, open_id)
        if not receive_id:
            logger.error("没有可用的 chat_id 或 open_id")
            return None

        path = Path(video_path)
        if not path.exists():
            logger.error(f"视频文件不存在: {video_path}")
            return None

        if duration_ms is None:
            duration_ms = _probe_video_duration_ms(path)
            if duration_ms:
                logger.debug(f"ffprobe 探测视频时长: {duration_ms}ms")

        # 封面：显式路径优先，否则 ffmpeg 抽首帧（临时文件用后即删）
        auto_thumb_path: Optional[str] = None
        effective_thumb = thumbnail_path
        if not effective_thumb:
            auto_thumb_path = _extract_video_thumbnail(path)
            effective_thumb = auto_thumb_path
            if not auto_thumb_path:
                logger.warning(
                    "视频消息无封面 image_key（未提供缩略图且 ffmpeg 不可用/失败），"
                    "客户端将不显示预览封面"
                )

        try:
            # 上传封面
            image_key = None
            if effective_thumb:
                thumb = Path(effective_thumb)
                if thumb.exists():
                    with self._tm.lock:
                        thumb_req = (
                            CreateImageRequest.builder()
                            .request_body(
                                CreateImageRequestBody.builder()
                                .image_type("message")
                                .image(open(thumb, "rb"))
                                .build()
                            )
                            .build()
                        )
                        thumb_resp = self._tm.client.im.v1.image.create(thumb_req)
                    if thumb_resp.success():
                        image_key = thumb_resp.data.image_key
                    else:
                        logger.error(
                            f"上传视频封面失败: {thumb_resp.code} - {thumb_resp.msg}"
                        )
                else:
                    logger.warning(f"封面文件不存在，跳过: {effective_thumb}")

            # 上传视频（携带时长）
            body = (
                CreateFileRequestBody.builder()
                .file_type("mp4")
                .file_name(path.name)
                .file(open(path, "rb"))
            )
            if duration_ms:
                body = body.duration(duration_ms)
            with self._tm.lock:
                upload_req = (
                    CreateFileRequest.builder().request_body(body.build()).build()
                )
                upload_resp = self._tm.client.im.v1.file.create(upload_req)

            if not upload_resp.success():
                logger.error(f"上传视频失败: {upload_resp.code} - {upload_resp.msg}")
                return None

            file_key = upload_resp.data.file_key
            content = {"file_key": file_key}
            if image_key:
                content["image_key"] = image_key

            with self._tm.lock:
                request = (
                    CreateMessageRequest.builder()
                    .receive_id_type(receive_id_type)
                    .request_body(
                        CreateMessageRequestBody.builder()
                        .receive_id(receive_id)
                        .msg_type("media")
                        .content(json.dumps(content))
                        .build()
                    )
                    .build()
                )
                response = self._tm.client.im.v1.message.create(request)

            if not response.success():
                logger.error(f"发送视频失败: {response.code} - {response.msg}")
                return None

            platform_id = response.data.message_id
            logger.info(f"视频已发送 ({receive_id_type}): {platform_id}")
            return platform_id
        finally:
            if auto_thumb_path:
                Path(auto_thumb_path).unlink(missing_ok=True)
