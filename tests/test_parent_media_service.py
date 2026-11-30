"""
测试渲染管线 v4 · parent media 适配器测试。

unit:        canonical JSON / digest 语义
integration: 提交、幂等重放、409、摘要门、票路由 fail-fast、观察视图精确形状、API 层
"""

import uuid
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from src.api.v1.parent_media import router as parent_media_router
from src.core.database import get_db
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask
from src.models.received_message import ReceivedMessage
from src.services.parent_media_contracts import (
    ParentMediaRenderRequest,
    canonical_json,
    digest_of,
)
from src.services.parent_media_service import (
    TICKET_MESSAGE_TYPE,
    TICKET_SENDER,
    WORKORDER_BIZ,
    ParentMediaConfig,
    ParentMediaConflictError,
    ParentMediaDigestError,
    TicketRoutingError,
    get_task_view,
    submit_render_task,
)

# --- fixture：savepoint 隔离（service 内部会 commit，必须落在 savepoint 里）---


@pytest.fixture
def pm_db(db_engine):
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
def pm_consumer(pm_db):
    consumer = Consumer(
        name="svc-media-test",
        type="agent",
        owner_name="ops",
        owner_email="ops@example.com",
        permissions=[],
    )
    pm_db.add(consumer)
    pm_db.flush()
    return consumer


@pytest.fixture
def pm_config(pm_consumer, monkeypatch):
    monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", "aiservice-test")
    monkeypatch.setenv("PARENT_MEDIA_TICKET_CONSUMER_ID", pm_consumer.consumer_id)
    monkeypatch.setenv("PARENT_MEDIA_TICKET_BOT_ID", "ops")
    return ParentMediaConfig.from_env()


# --- 请求构造（合法的 parent.storybook 样本） ---


def build_storybook_request(
    idempotency_key: str = "pm-test:001", model: str = "gemini-image-test"
) -> dict:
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
                "width": 64,
                "height": 64,
                "mimeType": "image/png",
            },
        },
        "plan": {
            "title": "天上为什么会有冰",
            "learningGoal": "理解冰雹的成因",
            "visualStyle": "温暖的手绘蜡笔风格，圆角造型",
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
                    "visualPrompt": "a warm crayon scene of clouds and ice",
                    "characterIds": ["xiaoling"],
                },
                {
                    "pageNumber": 2,
                    "text": "就像果汁冻成冰块。",
                    "visualPrompt": "juice freezing into ice cubes, crayon style",
                    "characterIds": ["xiaoling"],
                },
                {
                    "pageNumber": 3,
                    "text": "云朵里的小精灵撒下了冰块。",
                    "visualPrompt": "a little sprite scattering ice from a cloud",
                    "characterIds": ["xiaoling"],
                },
            ],
        },
    }
    return {
        "schemaVersion": 1,
        "requestId": str(uuid.uuid4()),
        "idempotency_key": idempotency_key,
        "capability": "parent.storybook",
        "stage": "render",
        "revision": 0,
        "model": model,
        "policyVersion": "smartbaby.parent-media@3",
        "promptVersion": "default@1",
        "instructions": "Render the approved plan faithfully.",
        "targetDigest": digest_of(target),
        "target": target,
        "revisionInstructions": [],
        "provenance": "synthetic_fixture",
        "limits": {
            "maxAssetBytes": 1048576,
            "maxTotalAssetBytes": 8388608,
            "maxTextLength": 2000,
        },
    }


# --- unit：canonical JSON / digest ---


def build_video_request() -> dict:
    payload = build_storybook_request()
    payload["capability"] = "parent.video"
    payload["target"]["input"]["spec"] = {
        "sceneCount": 3,
        "width": 64,
        "height": 64,
        "durationMs": 3000,
        "fps": 24,
        "mimeType": "video/mp4",
        "narration": False,
        "subtitles": False,
    }
    pages = payload["target"]["plan"].pop("pages")
    payload["target"]["plan"]["scenes"] = [
        {
            "sceneNumber": page["pageNumber"],
            "narration": "",
            "subtitle": "",
            "visualPrompt": page["visualPrompt"],
            "characterIds": page["characterIds"],
            "durationMs": 1000,
        }
        for page in pages
    ]
    payload["targetDigest"] = digest_of(payload["target"])
    return payload


@pytest.mark.unit
class TestAdmission:
    @pytest.mark.parametrize("lane", ["real", "unknown_model"])
    def test_real_and_custom_model_tasks_are_admitted(self, lane, monkeypatch):
        payload = build_storybook_request()
        if lane == "real":
            payload["provenance"] = "real"
        if lane == "unknown_model":
            payload["model"] = "other-model"
        db = Mock()
        db.query.return_value.filter.return_value.first.side_effect = [
            None,
            Mock(consumer_id="antigravity"),
        ]
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        response = make_client(db).post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        )
        assert response.status_code == 202
        assert response.headers.get("Location", "").startswith(
            "/api/v1/parent-media/tasks/"
        )

    def test_legacy_unsupported_task_still_replays(self, monkeypatch):
        payload = build_video_request()
        payload["provenance"] = "real"
        payload["model"] = "legacy-model"
        task = Mock(
            task_id="pmt_legacy", status="succeeded", request_digest=digest_of(payload)
        )
        db = Mock()
        db.query.return_value.filter.return_value.first.return_value = task
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        response = make_client(db).post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        )
        assert response.status_code == 202
        assert response.json() == {"task_id": "pmt_legacy", "status": "queued"}
        db.add.assert_not_called()
        db.commit.assert_not_called()

    @pytest.mark.parametrize("unit", ["pages", "scenes"])
    def test_empty_plan_is_422_without_database_access(self, unit, monkeypatch):
        payload = (
            build_video_request() if unit == "scenes" else build_storybook_request()
        )
        payload["target"]["plan"][unit] = []
        payload["targetDigest"] = digest_of(payload["target"])
        db = Mock()
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        response = make_client(db).post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        )
        assert response.status_code == 422
        assert any(error["loc"][-1] == unit for error in response.json()["detail"])
        db.query.assert_not_called()
        db.add.assert_not_called()


class TestCanonicalJson:
    @pytest.mark.unit
    def test_key_sorting_and_no_whitespace(self):
        assert (
            canonical_json({"b": 1, "a": {"d": 2, "c": 3}})
            == '{"a":{"c":3,"d":2},"b":1}'
        )

    @pytest.mark.unit
    def test_unicode_raw_and_array_order(self):
        assert canonical_json({"k": ["ü", "你"]}) == '{"k":["ü","你"]}'

    @pytest.mark.unit
    def test_digest_shape(self):
        digest = digest_of({})
        assert digest.startswith("sha256:") and len(digest) == 71


# --- integration：service 层 ---


@pytest.mark.integration
class TestSubmitRenderTask:
    @pytest.mark.parametrize("model", ["gemini-image-test", "gemini-image"])
    def test_supported_fixture_models_create_tasks(self, pm_db, pm_config, model):
        task, created = submit_render_task(
            pm_db,
            pm_config,
            ParentMediaRenderRequest.model_validate(
                build_storybook_request(model=model)
            ),
        )
        assert created is True
        assert task.request_payload["model"] == model

    @pytest.mark.parametrize("lane", ["real", "unknown_model", "video"])
    def test_real_custom_model_and_video_create_task_and_ticket(
        self, pm_db, pm_config, lane
    ):
        payload = (
            build_video_request() if lane == "video" else build_storybook_request()
        )
        if lane == "real":
            payload["provenance"] = "real"
        if lane == "unknown_model":
            payload["model"] = "other-model"
        task, created = submit_render_task(
            pm_db, pm_config, ParentMediaRenderRequest.model_validate(payload)
        )
        assert created is True
        assert pm_db.query(ParentMediaTask).count() == 1
        assert pm_db.query(ReceivedMessage).count() == 1

    def test_creates_task_and_ticket(self, pm_db, pm_config):
        request = ParentMediaRenderRequest.model_validate(build_storybook_request())
        task, created = submit_render_task(pm_db, pm_config, request)

        assert created is True
        assert task.status == "queued"
        assert task.capability == "parent.storybook"
        assert task.request_digest.startswith("sha256:")

        ticket = (
            pm_db.query(ReceivedMessage)
            .filter(ReceivedMessage.message_id == task.ticket_message_id)
            .one()
        )
        assert ticket.message_type == TICKET_MESSAGE_TYPE
        assert ticket.sender_id == TICKET_SENDER
        assert ticket.bot_id == "ops"
        assert ticket.status == "pending"
        assert ticket.consumer_id == pm_config.ticket_consumer_id
        assert ticket.content["biz"] == WORKORDER_BIZ
        assert ticket.content["ref"] == task.task_id
        assert ticket.content["work"] == "parent.storybook"
        assert ticket.content["specs"]["input"]["spec"]["pageCount"] == 3
        assert ticket.content["specs"]["plan"]["characters"][0]["id"] == "xiaoling"

    def test_idempotent_replay_returns_same_task(self, pm_db, pm_config):
        payload = build_storybook_request()
        request = ParentMediaRenderRequest.model_validate(payload)
        first, created_first = submit_render_task(pm_db, pm_config, request)
        second, created_second = submit_render_task(pm_db, pm_config, request)

        assert created_first is True and created_second is False
        assert second.task_id == first.task_id
        assert pm_db.query(ParentMediaTask).count() == 1
        assert (
            pm_db.query(ReceivedMessage)
            .filter(ReceivedMessage.message_type == TICKET_MESSAGE_TYPE)
            .count()
            == 1
        )

    def test_same_key_different_payload_conflicts(self, pm_db, pm_config):
        first, _ = submit_render_task(
            pm_db,
            pm_config,
            ParentMediaRenderRequest.model_validate(build_storybook_request()),
        )
        with pytest.raises(ParentMediaConflictError):
            submit_render_task(
                pm_db,
                pm_config,
                ParentMediaRenderRequest.model_validate(
                    build_storybook_request(model="another-model")
                ),
            )
        assert pm_db.query(ParentMediaTask).count() == 1
        assert first.status == "queued"

    def test_digest_mismatch_rejected_before_any_write(self, pm_db, pm_config):
        payload = build_storybook_request()
        payload["targetDigest"] = "sha256:" + "0" * 64
        with pytest.raises(ParentMediaDigestError):
            submit_render_task(
                pm_db, pm_config, ParentMediaRenderRequest.model_validate(payload)
            )
        assert pm_db.query(ParentMediaTask).count() == 0

    def test_missing_ticket_consumer_fails_fast(self, pm_db, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", "aiservice-test")
        monkeypatch.setenv("PARENT_MEDIA_TICKET_CONSUMER_ID", "no_such_consumer")
        monkeypatch.setenv("PARENT_MEDIA_TICKET_BOT_ID", "ops")
        config = ParentMediaConfig.from_env()
        with pytest.raises(TicketRoutingError):
            submit_render_task(
                pm_db,
                config,
                ParentMediaRenderRequest.model_validate(build_storybook_request()),
            )
        assert pm_db.query(ParentMediaTask).count() == 0
        assert pm_db.query(ReceivedMessage).count() == 0

    def test_unknown_field_rejected_by_contract_schema(self):
        payload = {**build_storybook_request(), "rogue_field": 1}
        with pytest.raises(ValidationError):
            ParentMediaRenderRequest.model_validate(payload)


@pytest.mark.integration
class TestObserveView:
    def _submitted(self, pm_db, pm_config):
        request = ParentMediaRenderRequest.model_validate(build_storybook_request())
        task, _ = submit_render_task(pm_db, pm_config, request)
        return task

    def test_queued_shape_exact(self, pm_db, pm_config):
        task = self._submitted(pm_db, pm_config)
        view = get_task_view(pm_db, pm_config.principal, task.task_id)
        assert view == {"task_id": task.task_id, "status": "queued"}

    def test_succeeded_shape_exact(self, pm_db, pm_config):
        task = self._submitted(pm_db, pm_config)
        task.status = "succeeded"
        task.result_payload = {"assets": [], "captions": []}
        task.response_metadata = {
            "model": "gemini-image-test",
            "responseId": "synthetic:x",
        }
        pm_db.commit()
        view = get_task_view(pm_db, pm_config.principal, task.task_id)
        assert set(view) == {"task_id", "status", "result", "responseMetadata"}
        assert view["responseMetadata"]["model"] == "gemini-image-test"

    def test_failed_shape_with_and_without_receipt(self, pm_db, pm_config):
        task = self._submitted(pm_db, pm_config)
        task.status = "failed"
        task.error_code = "RENDER_FAILED"
        task.error_message = "Rendering could not complete."
        pm_db.commit()
        view = get_task_view(pm_db, pm_config.principal, task.task_id)
        assert set(view) == {"task_id", "status", "error"}
        assert view["error"] == {
            "code": "RENDER_FAILED",
            "message": "Rendering could not complete.",
        }

        # 残缺元数据视为未知：省略而不是原样透出
        task.response_metadata = {"model": "gemini-image-test"}
        pm_db.commit()
        view = get_task_view(pm_db, pm_config.principal, task.task_id)
        assert set(view) == {"task_id", "status", "error"}

        task.response_metadata = {
            "model": "gemini-image-test",
            "responseId": "synthetic:x",
        }
        pm_db.commit()
        view = get_task_view(pm_db, pm_config.principal, task.task_id)
        assert set(view) == {"task_id", "status", "error", "responseMetadata"}

    def test_unknown_task_is_none(self, pm_db, pm_config):
        assert get_task_view(pm_db, pm_config.principal, "pmt_nope") is None

    def test_principal_scoping(self, pm_db, pm_config):
        task = self._submitted(pm_db, pm_config)
        assert get_task_view(pm_db, "someone-else", task.task_id) is None


# --- integration：API 层（TestClient，只挂本 router） ---


def make_client(db) -> TestClient:
    app = FastAPI()
    app.include_router(parent_media_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


AUTH = {"Authorization": "Bearer pm-test-secret"}


@pytest.mark.integration
class TestParentMediaApi:
    def test_unconfigured_secret_is_503(self, pm_db, monkeypatch):
        monkeypatch.delenv("PARENT_MEDIA_ADAPTER_SECRET", raising=False)
        client = make_client(pm_db)
        response = client.post(
            "/api/v1/parent-media/tasks", json=build_storybook_request(), headers=AUTH
        )
        assert response.status_code == 503

    def test_wrong_secret_is_401(self, pm_db, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        client = make_client(pm_db)
        response = client.post(
            "/api/v1/parent-media/tasks",
            json=build_storybook_request(),
            headers={"Authorization": "Bearer wrong"},
        )
        assert response.status_code == 401

    def test_submit_202_body_exact(self, pm_db, pm_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        client = make_client(pm_db)
        response = client.post(
            "/api/v1/parent-media/tasks",
            json=build_storybook_request(),
            headers=AUTH,
        )
        assert response.status_code == 202
        body = response.json()
        assert set(body) == {"task_id", "status"}
        assert body["status"] == "queued"
        assert body["task_id"].startswith("pmt_")

    def test_replay_202_same_task_id(self, pm_db, pm_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        client = make_client(pm_db)
        payload = build_storybook_request()
        first = client.post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        ).json()
        second = client.post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        ).json()
        assert first["task_id"] == second["task_id"]
        assert pm_db.query(ParentMediaTask).count() == 1

    def test_conflict_is_409(self, pm_db, pm_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        client = make_client(pm_db)
        client.post(
            "/api/v1/parent-media/tasks", json=build_storybook_request(), headers=AUTH
        )
        response = client.post(
            "/api/v1/parent-media/tasks",
            json=build_storybook_request(model="other"),
            headers=AUTH,
        )
        assert response.status_code == 409

    def test_bad_digest_is_400(self, pm_db, pm_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        payload = build_storybook_request()
        payload["targetDigest"] = "sha256:" + "f" * 64
        response = make_client(pm_db).post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        )
        assert response.status_code == 400

    def test_observe_unknown_is_404(self, pm_db, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        response = make_client(pm_db).get(
            "/api/v1/parent-media/tasks/pmt_nope", headers=AUTH
        )
        assert response.status_code == 404

    def test_observe_queued_shape(self, pm_db, pm_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        client = make_client(pm_db)
        task_id = client.post(
            "/api/v1/parent-media/tasks", json=build_storybook_request(), headers=AUTH
        ).json()["task_id"]
        response = client.get(f"/api/v1/parent-media/tasks/{task_id}", headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"task_id": task_id, "status": "queued"}

    def test_unknown_field_is_422(self, pm_db, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "pm-test-secret")
        payload = {**build_storybook_request(), "rogue": True}
        response = make_client(pm_db).post(
            "/api/v1/parent-media/tasks", json=payload, headers=AUTH
        )
        assert response.status_code == 422
