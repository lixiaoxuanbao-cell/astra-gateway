"""
测试渲染管线 v4 · 媒体工单 CLI（Agent 侧接单回写）测试。

unit:        PNG/JPEG 探针、资产校验、daemon 工单简报格式
integration: claim → succeed/fail 状态机（防双抢、终态不可变、receipt 精确形状）
"""

import base64
import importlib.util
import io
import pathlib
import random
import struct
import zlib

import pytest
from PIL import Image
from sqlalchemy.orm import sessionmaker

from agent.media_worker import assets as assets_mod
from agent.media_worker import media_cli as cli_mod
from agent.media_worker import store as store_mod
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask, new_task_id
from src.services.parent_media_contracts import (
    ParentMediaRenderRequest,
    digest_of,
)
from src.services.parent_media_service import ParentMediaConfig, submit_render_task

# --- fixture：savepoint 隔离（与 test_parent_media_service 同套路）---


@pytest.fixture
def mw_db(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    session = factory()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def mw_consumer(mw_db):
    consumer = Consumer(
        name="svc-media-worker-test",
        type="agent",
        owner_name="ops",
        owner_email="ops@example.com",
        permissions=[],
    )
    mw_db.add(consumer)
    mw_db.flush()
    return consumer


@pytest.fixture
def mw_config(mw_consumer, monkeypatch):
    monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", "aiservice-test")
    monkeypatch.setenv("PARENT_MEDIA_TICKET_CONSUMER_ID", mw_consumer.consumer_id)
    monkeypatch.setenv("PARENT_MEDIA_TICKET_BOT_ID", "ops")
    return ParentMediaConfig.from_env()


# --- 请求构造（storybook 3 页，测试线 provenance）---


def build_request(
    idempotency_key: str = "mw:001",
    provenance: str = "synthetic_fixture",
    max_asset_bytes: int = 1048576,
    max_amount: str = "0",
) -> ParentMediaRenderRequest:
    target = {
        "input": {
            "questionCore": "为什么天上会有冰？",
            "ageRange": {"minYears": 3, "maxYears": 6},
            "answer": {
                "body": "云里的小水滴冻成了冰粒，掉下来就是冰雹。就像你把果汁放进冰箱，冻成了小冰块。云朵里住着一位做冰块的小精灵，做大了就撒下来。",
                "factBasis": {
                    "coreFacts": ["云层高空水滴受冷凝结形成冰晶或冰雹"],
                    "boundaries": ["不讨论复杂的强对流微物理方程"],
                },
            },
            "spec": {
                "pageCount": 3,
                "width": 32,
                "height": 16,
                "mimeType": "image/png",
            },
        },
        "plan": {
            "title": "天上为什么会有冰",
            "learningGoal": "理解冰雹的成因",
            "visualStyle": "温暖的手绘蜡笔风格",
            "characters": [{"id": "xiaoling", "description": "好奇的小朋友"}],
            "continuityNotes": "环境设定在安静安全的室内起居室，手电筒光线投向墙面，角色外形一致。",
            "coReading": {
                "closing": "合上绘本，妈妈轻轻抱住小玲：天上的冰块真神奇！",
                "prompt": "提问孩子：你摸过冰块吗？感觉怎么样？",
                "adultGuidance": "在平坦安全的室内地面进行伴读，手电筒严禁照向眼睛。",
                "conditions": "室内平整地面，大人全程看护。",
            },
            "pages": [
                {
                    "pageNumber": 1,
                    "text": "云里的小水滴冻成了冰粒。",
                    "visualPrompt": "clouds and ice, crayon",
                    "characterIds": ["xiaoling"],
                },
                {
                    "pageNumber": 2,
                    "text": "就像果汁冻成冰块。",
                    "visualPrompt": "juice freezing, crayon",
                    "characterIds": ["xiaoling"],
                },
                {
                    "pageNumber": 3,
                    "text": "小精灵撒下了冰块。",
                    "visualPrompt": "sprite scattering ice, crayon",
                    "characterIds": ["xiaoling"],
                },
            ],
        },
    }
    import uuid

    return ParentMediaRenderRequest.model_validate(
        {
            "schemaVersion": 1,
            "requestId": str(uuid.uuid4()),
            "idempotency_key": idempotency_key,
            "capability": "parent.storybook",
            "stage": "render",
            "revision": 0,
            "model": "gemini-image-test",
            "policyVersion": "smartbaby.parent-media@3",
            "promptVersion": "default@1",
            "instructions": "Render the approved plan faithfully.",
            "targetDigest": digest_of(target),
            "target": target,
            "revisionInstructions": [],
            "provenance": provenance,
            "limits": {
                "maxAssetBytes": max_asset_bytes,
                "maxTotalAssetBytes": 8388608,
                "maxTextLength": 2000,
            },
        }
    )


@pytest.fixture
def submitted(mw_db, mw_config):
    tasks = []

    def _make(idem: str, provenance: str = "synthetic_fixture"):
        task, _ = submit_render_task(mw_db, mw_config, build_request(idem, provenance))
        tasks.append(task)

        return task

    yield _make


# --- 纯 Python PNG/JPEG 构造（测试夹具用）---


def make_png(width: int, height: int, entropy: bool = False) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + ctype
            + data
            + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
        )

    if entropy:
        rng = random.Random(width * 1000 + height)
        raw = b"".join(b"\x00" + rng.randbytes(width * 3) for _ in range(height))
    else:
        row = b"\x00" + bytes((120, 140, 200)) * width
        raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def make_fake_jpeg(width: int, height: int) -> bytes:
    sof = (
        struct.pack(">H", 11)
        + b"\x08"
        + struct.pack(">HH", height, width)
        + b"\x01\x01\x11\x00"
    )
    return b"\xff\xd8" + b"\xff\xc0" + sof + b"\xff\xd9"


def make_jpeg(width: int, height: int) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (width, height), (120, 140, 200)).save(output, format="JPEG")
    return output.getvalue()


# --- unit：资产探针与校验 ---


@pytest.mark.unit
class TestAssetProbe:
    def test_png_dims_roundtrip(self):
        width, height, mime = assets_mod._probe_image(make_png(32, 16), "p.png")
        assert (width, height, mime) == (32, 16, "image/png")

    def test_png_truncated_rejected(self):
        with pytest.raises(assets_mod.AssetError, match="PNG"):
            assets_mod._probe_image(make_png(32, 16)[:30], "p.png")

    def test_jpeg_dims_roundtrip(self):
        width, height, mime = assets_mod._probe_image(make_jpeg(24, 48), "p.jpg")
        assert (width, height, mime) == (24, 48, "image/jpeg")

    def test_jpeg_without_scan_data_rejected(self):
        with pytest.raises(assets_mod.AssetError, match="JPEG"):
            assets_mod._probe_image(make_fake_jpeg(24, 48), "p.jpg")

    def test_truncated_jpeg_scan_rejected(self):
        with pytest.raises(assets_mod.AssetError, match="JPEG"):
            assets_mod._probe_image(make_jpeg(24, 48)[:-40], "p.jpg")

    def test_png_bad_crc_rejected(self):
        damaged = bytearray(make_png(32, 16))
        damaged[29] ^= 1  # IHDR CRC 的最后一字节
        with pytest.raises(assets_mod.AssetError, match="PNG"):
            assets_mod._probe_image(bytes(damaged), "p.png")

    def test_png_huge_declared_size_rejected_without_decoding(self):
        damaged = bytearray(make_png(1, 1))
        damaged[16:24] = struct.pack(">II", 20000, 20000)
        damaged[29:33] = struct.pack(">I", zlib.crc32(damaged[12:29]) & 0xFFFFFFFF)
        with pytest.raises(assets_mod.AssetError, match="PNG"):
            assets_mod._probe_image(bytes(damaged), "p.png")

    def test_not_an_image_rejected(self):
        with pytest.raises(assets_mod.AssetError):
            assets_mod._probe_image(b"hello world", "p.png")


@pytest.mark.unit
class TestBuildResult:
    def _payload(self, provenance="synthetic_fixture", max_asset_bytes=1048576):
        return build_request(
            "br:001", provenance=provenance, max_asset_bytes=max_asset_bytes
        ).model_dump(mode="json", exclude_none=True)

    def _write_pages(self, tmp_path, count=3, width=32, height=16):
        for page in range(1, count + 1):
            (tmp_path / f"page_{page}.png").write_bytes(make_png(width, height))

    def test_happy_path_shape(self, tmp_path):
        self._write_pages(tmp_path)
        result, total = assets_mod.build_result(str(tmp_path), self._payload())
        assert [a["slot"] for a in result["assets"]] == ["page:1", "page:2", "page:3"]
        assert result["captions"] == []
        assert all(a["mimeType"] == "image/png" for a in result["assets"])
        # base64 解码必须还原原始字节
        raw1 = (tmp_path / "page_1.png").read_bytes()
        assert base64.b64decode(result["assets"][0]["dataBase64"]) == raw1
        assert total == sum(
            (tmp_path / f"page_{i}.png").stat().st_size for i in (1, 2, 3)
        )

    def test_missing_page_rejected(self, tmp_path):
        self._write_pages(tmp_path, count=2)
        with pytest.raises(assets_mod.AssetError, match="缺第 3 页"):
            assets_mod.build_result(str(tmp_path), self._payload())

    def test_wrong_dims_rejected(self, tmp_path):
        self._write_pages(tmp_path, width=31)
        with pytest.raises(assets_mod.AssetError, match="尺寸"):
            assets_mod.build_result(str(tmp_path), self._payload())

    def test_oversize_rejected(self, tmp_path):
        for page in range(1, 4):
            (tmp_path / f"page_{page}.png").write_bytes(make_png(32, 16, entropy=True))
        with pytest.raises(assets_mod.AssetError, match="超单资产上限"):
            assets_mod.build_result(str(tmp_path), self._payload(max_asset_bytes=128))

    def test_mime_mismatch_rejected(self, tmp_path):
        payload = self._payload()
        payload["target"]["input"]["spec"]["mimeType"] = "image/jpeg"
        (tmp_path / "page_1.jpg").write_bytes(make_png(32, 16))  # 内容其实是 PNG
        with pytest.raises(assets_mod.AssetError, match="实际格式"):
            assets_mod.build_result(str(tmp_path), payload)

    def test_jpeg_happy_path(self, tmp_path):
        payload = self._payload()
        payload["target"]["input"]["spec"]["mimeType"] = "image/jpeg"
        for page in range(1, 4):
            (tmp_path / f"page_{page}.jpg").write_bytes(make_jpeg(32, 16))
        result, _ = assets_mod.build_result(str(tmp_path), payload)
        assert [asset["mimeType"] for asset in result["assets"]] == ["image/jpeg"] * 3

    def test_video_with_storybook_spec_rejected(self, tmp_path):
        payload = self._payload()
        payload["capability"] = "parent.video"
        with pytest.raises(assets_mod.AssetError, match="invalid video request"):
            assets_mod.build_result(str(tmp_path), payload)


# --- unit：daemon 工单简报（scripts/antigravity_daemon.py 按路径加载）---


def _load_daemon():
    spec = importlib.util.spec_from_file_location(
        "antigravity_daemon_under_test",
        pathlib.Path(__file__).resolve().parents[1]
        / "scripts"
        / "antigravity_daemon.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.unit
class TestDaemonWorkorderBrief:
    def test_brief_contains_actions_and_envelope(self):
        daemon = _load_daemon()
        envelope = {
            "biz": "media.workorder.v1",
            "ref": "pmt_abc123",
            "work": "parent.storybook",
            "model": "gemini-image-test",
            "specs": {"limits": {"currency": "CNY"}},
        }
        brief = daemon.format_media_workorder(envelope)
        assert "media_cli claim --ref pmt_abc123" in brief
        assert "media_cli succeed --ref pmt_abc123" in brief
        assert "media_cli fail --ref pmt_abc123" in brief
        assert '"ref": "pmt_abc123"' in brief  # 信封 JSON 原样随附
        assert "无需回复飞书" in brief

    def test_brief_bad_envelope(self):
        daemon = _load_daemon()
        assert "信封解析失败" in daemon.format_media_workorder(None)

    def test_extract_routes_by_message_type(self):
        daemon = _load_daemon()
        workorder_row = {
            "message_type": "media_workorder",
            "content": {"biz": "media.workorder.v1", "ref": "pmt_x"},
        }
        assert "pmt_x" in daemon.extract_message_text(workorder_row)
        assert (
            daemon.extract_message_text(
                {"message_type": "text", "content": {"text": "你好"}}
            )
            == "你好"
        )
        assert (
            daemon.extract_message_text(
                {"message_type": "text", "content": '{"text": "yo"}'}
            )
            == "yo"
        )

    def test_resolve_target_conversation_for_media_workorder(self, monkeypatch):
        daemon = _load_daemon()
        media_cid = "0d4c2a3b-32e3-458d-bf74-06e01b57799f"
        monkeypatch.setattr(daemon, "get_aliases", lambda: {"media": media_cid})

        target_conv, reason = daemon.resolve_target_conversation(
            None, {"message_type": "media_workorder", "bot_id": "ops", "content": {}}
        )
        assert target_conv == media_cid
        assert "媒体工单专属路由" in reason

    def test_resolve_target_conversation_fallback_when_media_unbound(self, monkeypatch):
        daemon = _load_daemon()
        monkeypatch.setattr(daemon, "get_aliases", lambda: {})
        monkeypatch.setattr(
            daemon,
            "get_bot_conversation_id",
            lambda bot_id: "ops-conv-uuid" if bot_id == "ops" else None,
        )

        target_conv, reason = daemon.resolve_target_conversation(
            None, {"message_type": "media_workorder", "bot_id": "ops", "content": {}}
        )
        assert target_conv == "ops-conv-uuid"
        assert "Bot专属映射" in reason


# --- integration：claim / succeed / fail 状态机 ---


@pytest.mark.integration
class TestClaimWriteback:
    def _persist_guard_task(self, mw_db, idem, provenance):
        # 直接构造历史/异常工单：当前提交入口正确拒绝非测试线任务。
        request = build_request(idem, provenance=provenance)
        payload = request.model_dump(mode="json", exclude_none=True)
        task = ParentMediaTask(
            task_id=new_task_id(),
            principal="aiservice-test",
            idempotency_key=idem,
            request_digest=digest_of(payload),
            status="queued",
            capability="parent.storybook",
            request_payload=payload,
        )
        mw_db.add(task)
        mw_db.flush()
        return task

    def _pages(self, tmp_path):
        for page in range(1, 4):
            (tmp_path / f"page_{page}.png").write_bytes(make_png(32, 16))
        return str(tmp_path)

    def test_full_loop_succeed(self, mw_db, submitted, tmp_path):
        task = submitted("loop:001")
        ref = task.task_id

        assert store_mod.claim_task(mw_db, ref) is True
        task_row = store_mod.fetch_task(mw_db, ref)
        assert task_row["status"] == "running"

        result, _ = assets_mod.build_result(
            self._pages(tmp_path), task_row["request_payload"]
        )
        receipt = store_mod.build_receipt(task_row["request_payload"], ref)
        assert store_mod.mark_succeeded(mw_db, ref, result, receipt) is True

        final = store_mod.fetch_task(mw_db, ref)
        assert final["status"] == "succeeded"
        assert final["result_payload"] == result  # 精确形状原样入库
        assert final["response_metadata"] == {
            "model": "gemini-image-test",
            "responseId": f"gemini:{ref}",
        }
        assert final["terminal_at"] is not None

    def test_double_claim_rejected(self, mw_db, submitted):
        ref = submitted("loop:002").task_id
        assert store_mod.claim_task(mw_db, ref) is True
        assert store_mod.claim_task(mw_db, ref) is False

    def test_succeed_requires_running(self, mw_db, submitted, tmp_path):
        ref = submitted("loop:003").task_id
        task_row = store_mod.fetch_task(mw_db, ref)
        result, _ = assets_mod.build_result(
            self._pages(tmp_path), task_row["request_payload"]
        )
        receipt = store_mod.build_receipt(task_row["request_payload"], ref)
        assert store_mod.mark_succeeded(mw_db, ref, result, receipt) is False

    def test_terminal_immutable(self, mw_db, submitted, tmp_path):
        ref = submitted("loop:004").task_id
        assert store_mod.claim_task(mw_db, ref) is True
        task_row = store_mod.fetch_task(mw_db, ref)
        result, _ = assets_mod.build_result(
            self._pages(tmp_path), task_row["request_payload"]
        )
        receipt = store_mod.build_receipt(task_row["request_payload"], ref)
        assert store_mod.mark_succeeded(mw_db, ref, result, receipt) is True
        # 终态之后：成功/失败一律不再生效
        assert store_mod.mark_succeeded(mw_db, ref, result, receipt) is False
        assert store_mod.mark_failed(mw_db, ref, "LATE_FAILURE", "too late") is False

    def test_fail_path(self, mw_db, submitted):
        ref = submitted("loop:005").task_id
        assert store_mod.claim_task(mw_db, ref) is True
        assert (
            store_mod.mark_failed(mw_db, ref, "RENDER_FAILED", "image model busy")
            is True
        )
        final = store_mod.fetch_task(mw_db, ref)
        assert final["status"] == "failed"
        assert final["error_code"] == "RENDER_FAILED"
        assert final["error_message"] == "image model busy"
        assert final["response_metadata"] == {
            "model": "gemini-image-test",
            "responseId": f"gemini:{ref}",
        }
        assert store_mod.mark_failed(mw_db, ref, "LATE_FAILURE", "too late") is False
        assert (
            store_mod.fetch_task(mw_db, ref)["response_metadata"]
            == final["response_metadata"]
        )
        assert store_mod.claim_task(mw_db, ref) is False

    def test_error_validation(self):
        with pytest.raises(ValueError, match="error code"):
            store_mod.validate_error("oops", "bad code")
        with pytest.raises(ValueError, match="控制字符"):
            store_mod.validate_error("RENDER_FAILED", "bad \x01 message")

    def test_receipt_guards_real_route(self, mw_db):
        task = self._persist_guard_task(mw_db, "loop:006", provenance="real")
        task_row = store_mod.fetch_task(mw_db, task.task_id)
        with pytest.raises(ValueError, match="synthetic_fixture"):
            store_mod.build_receipt(task_row["request_payload"], task.task_id)
        assert store_mod.claim_task(mw_db, task.task_id) is True
        assert store_mod.mark_failed(
            mw_db, task.task_id, "RENDER_FAILED", "unknown cost"
        )
        assert store_mod.fetch_task(mw_db, task.task_id)["response_metadata"] is None

    def test_missing_model_keeps_metadata_unknown(self, mw_db):
        task = self._persist_guard_task(
            mw_db, "loop:007", provenance="synthetic_fixture"
        )
        task_row = store_mod.fetch_task(mw_db, task.task_id)
        req_without_model = dict(task_row["request_payload"])
        req_without_model["model"] = ""
        with pytest.raises(ValueError, match="model"):
            store_mod.build_response_metadata(req_without_model, task.task_id)

    @pytest.mark.unit
    def test_failed_show_includes_known_receipt(self):
        meta = {
            "model": "gemini-image-test",
            "responseId": "gemini:pmt_test",
        }
        view = cli_mod._public_task(
            {
                "task_id": "pmt_test",
                "status": "failed",
                "capability": "parent.storybook",
                "error_code": "RENDER_FAILED",
                "error_message": "busy",
                "terminal_at": None,
                "result_payload": None,
                "response_metadata": meta,
                "receipt_payload": meta,
            }
        )
        assert view["responseMetadata"] == meta
