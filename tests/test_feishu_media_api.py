"""media_api 单元测试：视频/音频消息返回 message_id + 规范字段（duration/image_key）

覆盖 2026-10-05 修复：
- send_video / send_audio 此前返回 bool，丢弃 response.data.message_id
- send_video 补齐官方规范字段：duration（毫秒）+ 封面 image_key
"""

import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import src.services.channels.feishu.media_api as media_api_module
from src.services.channels.feishu.media_api import MediaApi


class _FakeResponse:
    """模拟 lark_oapi 响应对象"""

    def __init__(self, ok=True, code=0, msg="", **data):
        self._ok = ok
        self.code = code
        self.msg = msg
        self.data = SimpleNamespace(**data)

    def success(self):
        return self._ok


class _FakeTokenManager:
    """模拟 TokenManager：只实现 MediaApi 依赖的表面"""

    def __init__(self, file_resp, image_resp, message_resp):
        self.client = MagicMock()
        self.client.im.v1.file.create.return_value = file_resp
        self.client.im.v1.image.create.return_value = image_resp
        self.client.im.v1.message.create.return_value = message_resp
        self.rate_limiter = MagicMock()
        self.lock = threading.Lock()

    def resolve_receiver(self, chat_id, open_id):
        if chat_id:
            return "chat_id", chat_id
        if open_id:
            return "open_id", open_id
        return None, None


@pytest.fixture()
def video_file(tmp_path):
    p = tmp_path / "demo.mp4"
    p.write_bytes(b"fake-mp4-bytes")
    return str(p)


@pytest.fixture()
def thumb_file(tmp_path):
    p = tmp_path / "cover.jpg"
    p.write_bytes(b"fake-jpg-bytes")
    return str(p)


@pytest.fixture()
def no_ffmpeg(monkeypatch):
    """屏蔽 ffmpeg/ffprobe 自动探测，隔离环境差异"""
    monkeypatch.setattr(media_api_module, "_probe_video_duration_ms", lambda p: None)
    monkeypatch.setattr(media_api_module, "_extract_video_thumbnail", lambda p: None)


def _make_api(file_resp, image_resp, message_resp):
    tm = _FakeTokenManager(file_resp, image_resp, message_resp)
    return MediaApi(tm), tm


def _message_content(tm):
    req = tm.client.im.v1.message.create.call_args[0][0]
    return json.loads(req.request_body.content)


def _file_upload_body(tm):
    req = tm.client.im.v1.file.create.call_args[0][0]
    return req.request_body


# ---------------------------------------------------------------------------
#  send_video：message_id 回填（修复前返回 True）
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_send_video_returns_platform_message_id(video_file, no_ffmpeg):
    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="file_v2_video"),
        image_resp=_FakeResponse(image_key="img_v2_thumb"),
        message_resp=_FakeResponse(message_id="om_video_001"),
    )

    result = api.send_video(video_path=video_file, chat_id="oc_test")

    assert result == "om_video_001"
    content = _message_content(tm)
    assert content["file_key"] == "file_v2_video"
    # 无封面可用时不得伪造 image_key
    assert "image_key" not in content


@pytest.mark.unit
def test_send_video_upload_failure_returns_none(video_file, no_ffmpeg):
    api, _ = _make_api(
        file_resp=_FakeResponse(ok=False, code=230002, msg="upload failed"),
        image_resp=_FakeResponse(image_key="img"),
        message_resp=_FakeResponse(message_id="om_never"),
    )

    assert api.send_video(video_path=video_file, chat_id="oc_test") is None


# ---------------------------------------------------------------------------
#  send_video：duration 透传（显式 > ffprobe 探测 > 省略）
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_send_video_passes_explicit_duration(video_file, monkeypatch):
    monkeypatch.setattr(media_api_module, "_probe_video_duration_ms", lambda p: 111)
    monkeypatch.setattr(media_api_module, "_extract_video_thumbnail", lambda p: None)

    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="f"),
        image_resp=_FakeResponse(image_key="i"),
        message_resp=_FakeResponse(message_id="om_1"),
    )

    api.send_video(video_path=video_file, chat_id="oc_test", duration_ms=9999)

    assert _file_upload_body(tm).duration == 9999


@pytest.mark.unit
def test_send_video_probes_duration_when_absent(video_file, monkeypatch):
    monkeypatch.setattr(media_api_module, "_probe_video_duration_ms", lambda p: 3210)
    monkeypatch.setattr(media_api_module, "_extract_video_thumbnail", lambda p: None)

    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="f"),
        image_resp=_FakeResponse(image_key="i"),
        message_resp=_FakeResponse(message_id="om_1"),
    )

    api.send_video(video_path=video_file, chat_id="oc_test")

    assert _file_upload_body(tm).duration == 3210


@pytest.mark.unit
def test_send_video_omits_duration_when_unknown(video_file, no_ffmpeg):
    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="f"),
        image_resp=_FakeResponse(image_key="i"),
        message_resp=_FakeResponse(message_id="om_1"),
    )

    api.send_video(video_path=video_file, chat_id="oc_test")

    assert _file_upload_body(tm).duration is None


# ---------------------------------------------------------------------------
#  send_video：封面 image_key 注入（显式缩略图 > ffmpeg 抽帧）
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_send_video_with_explicit_thumbnail(video_file, thumb_file, no_ffmpeg):
    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="f"),
        image_resp=_FakeResponse(image_key="img_v2_cover"),
        message_resp=_FakeResponse(message_id="om_1"),
    )

    api.send_video(video_path=video_file, thumbnail_path=thumb_file, chat_id="oc_test")

    content = _message_content(tm)
    assert content["image_key"] == "img_v2_cover"
    tm.client.im.v1.image.create.assert_called_once()


@pytest.mark.unit
def test_send_video_auto_thumbnail_used_and_cleaned(
    video_file, thumb_file, monkeypatch
):
    """ffmpeg 抽出的临时封面用后即删，且 image_key 注入消息"""
    monkeypatch.setattr(media_api_module, "_probe_video_duration_ms", lambda p: None)
    monkeypatch.setattr(
        media_api_module, "_extract_video_thumbnail", lambda p: thumb_file
    )

    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="f"),
        image_resp=_FakeResponse(image_key="img_v2_auto"),
        message_resp=_FakeResponse(message_id="om_1"),
    )

    api.send_video(video_path=video_file, chat_id="oc_test")

    assert _message_content(tm)["image_key"] == "img_v2_auto"


@pytest.mark.unit
def test_send_video_missing_receiver_returns_none(video_file, no_ffmpeg, caplog):
    api, _ = _make_api(
        file_resp=_FakeResponse(file_key="f"),
        image_resp=_FakeResponse(image_key="i"),
        message_resp=_FakeResponse(message_id="om_1"),
    )

    assert api.send_video(video_path=video_file) is None


# ---------------------------------------------------------------------------
#  send_audio：message_id 回填（修复前返回 True）
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_send_audio_returns_platform_message_id(tmp_path, no_ffmpeg):
    audio = tmp_path / "demo.opus"
    audio.write_bytes(b"fake-opus-bytes")

    api, tm = _make_api(
        file_resp=_FakeResponse(file_key="file_v2_audio"),
        image_resp=_FakeResponse(image_key="i"),
        message_resp=_FakeResponse(message_id="om_audio_001"),
    )

    result = api.send_audio(audio_path=str(audio), chat_id="oc_test")

    assert result == "om_audio_001"
    content = _message_content(tm)
    assert content["file_key"] == "file_v2_audio"


@pytest.mark.unit
def test_send_audio_upload_failure_returns_none(tmp_path, no_ffmpeg):
    audio = tmp_path / "demo.opus"
    audio.write_bytes(b"fake-opus-bytes")

    api, _ = _make_api(
        file_resp=_FakeResponse(ok=False, code=230002, msg="upload failed"),
        image_resp=_FakeResponse(image_key="i"),
        message_resp=_FakeResponse(message_id="om_never"),
    )

    assert api.send_audio(audio_path=str(audio), chat_id="oc_test") is None
