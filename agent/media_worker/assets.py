"""图片/MP4资产校验与 result_payload 组装（契约 §3.2 / §5）。

规则（来自票面 specs，不得自行放宽）：
- 每页恰好一个 asset，slot 严格 page:1..N 顺序
- 尺寸/MIME 与 specs.input.spec 完全一致（不得改尺寸、不得换格式）
- dataBase64 为标准 padded RFC4648，解码后完整可解码
- 单资产 ≤ limits.maxAssetBytes，总量 ≤ limits.maxTotalAssetBytes
- 绘本 captions 恒 []
- 视频完整探测/解码，尺寸、H.264/AAC、时长、帧率、音轨匹配显式规格；
  captions 从批准计划取得。实际旁白/字幕像素及内容语义仍须独立 post_review。
"""

from __future__ import annotations

import base64
import io
import pathlib
import shutil
import subprocess
import tempfile
import typing as t
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from src.services.parent_media_contracts import (
    ParentMediaRenderRequest,
    ParentMediaRenderRequestByVersion,
    ParentMediaRenderRequestV4,
    RenderPlanV4,
    VideoSpec,
)

_EXT_BY_MIME = {"image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"}}
_MIME_BY_FORMAT = {"PNG": "image/png", "JPEG": "image/jpeg"}
_MAX_IMAGE_PIXELS = 8192 * 8192  # 契约 StorybookSpec 的最大尺寸


class AssetError(Exception):
    """资产不符合票面规格（消息可直接展示给渲染方）。"""


def build_result(assets_dir: str, request_payload: dict) -> t.Tuple[dict, int]:
    """校验目录内 page_N 图片并组装契约形状的 result_payload。

    Returns: (result_payload, 总字节数)
    Raises: AssetError —— 任何不合规项
    """
    capability = request_payload["capability"]
    if capability == "parent.video":
        return _build_video_result(assets_dir, request_payload)
    if capability != "parent.storybook":
        raise AssetError(f"unsupported capability: {capability}")

    try:
        adapter: TypeAdapter[
            t.Union[ParentMediaRenderRequest, ParentMediaRenderRequestV4]
        ] = TypeAdapter(ParentMediaRenderRequestByVersion)
        adapter.validate_python(request_payload)
    except ValidationError as exc:
        raise AssetError("invalid storybook request") from exc

    spec = request_payload["target"]["input"]["spec"]
    limits = request_payload["limits"]
    want_mime = spec["mimeType"]
    if want_mime not in _EXT_BY_MIME:
        raise AssetError(f"票面 mimeType 不受支持: {want_mime}")

    directory = pathlib.Path(assets_dir)
    if not directory.is_dir():
        raise AssetError(f"assets 目录不存在: {assets_dir}")

    assets = []
    total_bytes = 0
    if "pageCount" in spec:
        expected_pages = spec["pageCount"]
    else:
        plan_pages = (request_payload.get("target", {}).get("plan", {}) or {}).get("pages") or []
        expected_pages = len(plan_pages)
        if not (spec["minPageCount"] <= expected_pages <= spec["maxPageCount"]):
            raise AssetError(
                f"计划页数 {expected_pages} 超出票面范围 {spec['minPageCount']}..{spec['maxPageCount']}"
            )
    for page in range(1, expected_pages + 1):
        path = _find_page_file(directory, page, want_mime)
        file_size = path.stat().st_size
        if file_size > limits["maxAssetBytes"]:
            raise AssetError(
                f"{path.name} {file_size}B 超单资产上限 {limits['maxAssetBytes']}B"
            )
        if total_bytes + file_size > limits["maxTotalAssetBytes"]:
            raise AssetError(
                f"累计 {total_bytes + file_size}B 超总量上限 {limits['maxTotalAssetBytes']}B"
            )
        raw = path.read_bytes()
        if len(raw) > limits["maxAssetBytes"]:
            raise AssetError(
                f"{path.name} {len(raw)}B 超单资产上限 {limits['maxAssetBytes']}B"
            )
        if total_bytes + len(raw) > limits["maxTotalAssetBytes"]:
            raise AssetError(
                f"累计 {total_bytes + len(raw)}B 超总量上限 {limits['maxTotalAssetBytes']}B"
            )
        width, height, detected_mime = _probe_image(
            raw, path.name, expected_size=(spec["width"], spec["height"])
        )
        if detected_mime != want_mime:
            raise AssetError(f"{path.name} 实际格式 {detected_mime} ≠ 票面 {want_mime}")
        total_bytes += len(raw)
        assets.append(
            {
                "slot": f"page:{page}",
                "mimeType": want_mime,
                "dataBase64": base64.b64encode(raw).decode("ascii"),
            }
        )

    return {"assets": assets, "captions": []}, total_bytes


class _ProbeStream(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    codec_type: str
    codec_name: str
    width: t.Optional[int] = None
    height: t.Optional[int] = None
    pix_fmt: t.Optional[str] = None
    avg_frame_rate: t.Optional[str] = None


class _ProbeFormat(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    duration: str
    format_name: str


class _VideoProbe(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    streams: t.List[_ProbeStream]
    format: _ProbeFormat


def _media_tool_output(tool: str, arguments: t.List[str], timeout: int) -> bytes:
    binary = shutil.which(tool)
    if binary is None:
        raise AssetError(f"required media tool unavailable: {tool}")
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.run(
                [binary, *arguments],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AssetError(f"video validation tool failed: {tool}") from exc
        if process.returncode != 0:
            raise AssetError(f"video validation failed: {tool}")
        output.seek(0)
        data = output.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise AssetError("video probe output limit exceeded")
        return data


def _build_video_result(
    assets_dir: str, request_payload: t.Dict[str, object]
) -> t.Tuple[dict, int]:
    try:
        adapter: TypeAdapter[
            t.Union[ParentMediaRenderRequest, ParentMediaRenderRequestV4]
        ] = TypeAdapter(ParentMediaRenderRequestByVersion)
        request = adapter.validate_python(request_payload)
    except ValidationError as exc:
        raise AssetError("invalid video request") from exc
    spec = request.target.input.spec
    if not isinstance(spec, VideoSpec) or request.target.plan.scenes is None:
        raise AssetError("video request requires video spec and scenes")
    path = pathlib.Path(assets_dir) / "video.mp4"
    if path.is_symlink() or not path.is_file():
        raise AssetError("missing regular video.mp4 asset")
    limit = min(request.limits.maxAssetBytes, request.limits.maxTotalAssetBytes)
    if path.stat().st_size > limit:
        raise AssetError("video asset byte limit exceeded")
    with path.open("rb") as source:
        raw = source.read(limit + 1)
    if not raw or len(raw) > limit:
        raise AssetError("video asset byte limit exceeded")
    if len(raw) < 12 or raw[4:8] != b"ftyp":
        raise AssetError("video asset is not MP4")
    # Validate the same bounded snapshot that is returned, rather than reopening
    # a worker-controlled source file between probe, decode and base64 encoding.
    with tempfile.TemporaryDirectory(prefix="gateway-video-probe-") as directory:
        snapshot = pathlib.Path(directory) / "video.mp4"
        snapshot.write_bytes(raw)
        probe_output = _media_tool_output(
            "ffprobe",
            [
                "-v",
                "error",
                "-threads",
                "1",
                "-protocol_whitelist",
                "file,pipe",
                "-show_entries",
                "stream=codec_type,codec_name,width,height,pix_fmt,avg_frame_rate:format=duration,format_name",
                "-of",
                "json",
                str(snapshot),
            ],
            120,
        )
        try:
            probe = _VideoProbe.model_validate_json(probe_output)
            video = [s for s in probe.streams if s.codec_type == "video"]
            audio = [s for s in probe.streams if s.codec_type == "audio"]
            duration = Decimal(probe.format.duration) * 1000
            fps = Fraction(video[0].avg_frame_rate or "0/1") if video else Fraction(0)
        except (
            ValidationError,
            InvalidOperation,
            ValueError,
            ZeroDivisionError,
        ) as exc:
            raise AssetError("invalid video probe data") from exc
        if (
            len(video) != 1
            or len(probe.streams) != len(video) + len(audio)
            or "mp4" not in probe.format.format_name.split(",")
            or video[0].codec_name != "h264"
            or video[0].pix_fmt != "yuv420p"
            or (video[0].width, video[0].height) != (spec.width, spec.height)
            or fps != spec.fps
            or not duration.is_finite()
            or abs(duration - spec.durationMs) > Decimal(1000) / spec.fps + 5
            or len(audio) != (1 if spec.narration else 0)
            or any(stream.codec_name != "aac" for stream in audio)
        ):
            raise AssetError("video codec/dimensions/timing/audio mismatch")
        _media_tool_output(
            "ffmpeg",
            [
                "-v",
                "error",
                "-xerror",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-filter_complex_threads",
                "1",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(snapshot),
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-threads",
                "1",
                "-f",
                "null",
                "-",
            ],
            900,
        )
    captions = []
    plan = request.target.plan
    if isinstance(plan, RenderPlanV4):
        assert plan.scenes is not None
        captions = [
            caption.model_dump(mode="json")
            for scene in plan.scenes
            for caption in scene.captions
        ]
    else:
        assert plan.scenes is not None
        start_ms = 0
        for scene in plan.scenes:
            end_ms = start_ms + scene.durationMs
            if spec.subtitles:
                captions.append(
                    {"startMs": start_ms, "endMs": end_ms, "text": scene.subtitle}
                )
            start_ms = end_ms
    return {
        "assets": [
            {
                "slot": "video",
                "mimeType": "video/mp4",
                "dataBase64": base64.b64encode(raw).decode("ascii"),
            }
        ],
        "captions": captions,
    }, len(raw)


def _find_page_file(directory: pathlib.Path, page: int, want_mime: str) -> pathlib.Path:
    """按页码找文件：page_N.<票面格式的合法扩展名>，缺页即报错。"""
    for ext in sorted(_EXT_BY_MIME[want_mime]):
        candidate = directory / f"page_{page}{ext}"
        if candidate.is_symlink():
            raise AssetError(f"{candidate.name} 不允许符号链接")
        if candidate.is_file():
            return candidate
    raise AssetError(
        f"缺第 {page} 页：期望 {directory}/page_{page}"
        f"（{'/'.join(sorted(_EXT_BY_MIME[want_mime]))}）"
    )


def _probe_image(
    raw: bytes, name: str, expected_size: t.Optional[t.Tuple[int, int]] = None
) -> t.Tuple[int, int, str]:
    """校验完整编码及像素，并返回 (宽, 高, 实际 MIME)。"""
    try:
        with Image.open(io.BytesIO(raw)) as image:
            width, height = image.size
            detected_mime = _MIME_BY_FORMAT.get(image.format)
            if detected_mime is None:
                raise AssetError(f"{name} 不是 PNG/JPEG 文件")
            if width * height > _MAX_IMAGE_PIXELS:
                raise AssetError(f"{name} 像素数超上限")
            if expected_size is not None and (width, height) != expected_size:
                raise AssetError(
                    f"{name} 尺寸 {width}x{height} ≠ 票面 {expected_size[0]}x{expected_size[1]}"
                )
            image.verify()
        # verify() 不解码 JPEG 熵编码；重新打开并 load() 才能发现损坏的像素数据。
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
    except (
        OSError,
        ValueError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
    ) as exc:
        raise AssetError(f"{name} PNG/JPEG 图像数据无法完整解码: {exc}") from exc
    return width, height, detected_mime
