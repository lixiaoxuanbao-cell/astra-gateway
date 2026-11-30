"""
parent-media @3 对接整改回归（AIService docs/parent-media-gateway-handoff.md 验收清单）。

测试证据分类（见 docs/design/parent_media_v3_gateway_integration_20261008.md）：
- 真实网关 handler：用 FastAPI TestClient 挂真实 router（chat_bridge / parent_media）、
  真实 service、真实 PostgreSQL；这里没有任何 mock 的业务逻辑。
- 模拟 worker：用 agent.media_worker.store 的真实 SQL 守卫函数代替 Agent daemon 回写。
- 不涉及任何外部模型调用，也不是 AIService 的 synthetic fixture 服务器。
"""

import copy
import json
import pathlib
import threading
import uuid
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from agent.media_worker import store as store_mod
from src.api.v1 import chat_bridge as chat_bridge_api
from src.api.v1.chat_bridge import router as chat_bridge_router
from src.api.v1.parent_media import router as parent_media_router
from src.core.database import get_db
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask
from src.models.received_message import ReceivedMessage
from src.services.chat_bridge_service import (
    CHAT_CAPABILITY_SYNC,
    ChatBridgeConfig,
    ChatBridgeConflictError,
    build_sync_specs,
    get_chat_task_view,
    submit_chat_task,
    validate_sync_request,
)
from src.services.parent_media_contracts import (
    ParentMediaRenderRequest,
    canonical_json,
    digest_matches,
    digest_of,
    legacy_digest_of,
)
from src.services.parent_media_service import (
    ParentMediaConfig,
    ParentMediaConflictError,
    submit_render_task,
)
from tests.test_chat_bridge import _sync_body
from tests.test_parent_media_service import build_storybook_request

SECRET = "v3-test-secret"
AUTH = {"Authorization": f"Bearer {SECRET}"}
VECTORS = json.loads(
    (pathlib.Path(__file__).parent / "fixtures" / "rfc8785_vectors.json").read_text(
        encoding="utf-8"
    )
)


# ---------------------------------------------------------------------------
# 1. RFC 8785 —— 向量由 AIService canonicalTargetJson / targetSha256 (TypeScript) 生成
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRfc8785:
    @pytest.mark.parametrize("case", VECTORS["ok"], ids=lambda c: c["name"])
    def test_matches_typescript_bytes_and_digest(self, case):
        value = json.loads(case["input_json"])
        assert canonical_json(value) == case["canonical"]
        assert digest_of(value) == case["digest"]

    @pytest.mark.parametrize("case", VECTORS["bad"], ids=lambda c: c["name"])
    def test_rejects_what_typescript_rejects(self, case):
        value = json.loads(case["input_json"])
        with pytest.raises(ValueError):
            canonical_json(value)

    def test_utf16_key_order_differs_from_code_point_order(self):
        # U+FFEE 的 UTF-16 码元 0xFFEE > 😀 的高代理项 0xD83D，但码点序相反
        assert canonical_json({"\U0001f600": 1, "\uffee": 2}) == '{"😀":1,"\uffee":2}'

    @pytest.mark.parametrize(
        "value,expected",
        [
            (-0.0, "0"),
            (1e21, "1e+21"),
            (1e20, "100000000000000000000"),
            (1e-6, "0.000001"),
            (1e-7, "1e-7"),
            (0.1, "0.1"),
            (5e-324, "5e-324"),
            (2**53 + 1, "9007199254740992"),
        ],
    )
    def test_ecmascript_number_serialization(self, value, expected):
        assert canonical_json(value) == expected

    @pytest.mark.parametrize(
        "bad",
        [
            float("nan"),
            float("inf"),
            float("-inf"),
            "\ud800",
            {"\udc00": 1},
            {1: 2},
            {1, 2},
            b"x",
        ],
    )
    def test_rejects_non_finite_and_non_json(self, bad):
        with pytest.raises(ValueError):
            canonical_json(bad)

    def test_rejects_cycles(self):
        loop: list = []
        loop.append(loop)
        with pytest.raises(ValueError):
            canonical_json(loop)

    def test_legacy_digest_stays_readable_for_old_tasks(self):
        payload = {"b": [1, 2], "a": "x"}
        old = legacy_digest_of(payload)
        assert digest_matches(old, payload)  # 旧任务摘要只读兼容
        assert digest_matches(digest_of(payload), payload)
        assert not digest_matches(old, {"b": [1, 2], "a": "y"})


# ---------------------------------------------------------------------------
# fixture：savepoint 会话 + 真实 router
# ---------------------------------------------------------------------------


@pytest.fixture
def v3_db(db_engine):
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
def v3_consumer(v3_db):
    consumer = Consumer(
        name="svc-v3-test",
        type="agent",
        owner_name="ops",
        owner_email="ops@example.com",
        permissions=[],
    )
    v3_db.add(consumer)
    v3_db.flush()
    return consumer


@pytest.fixture
def v3_env(v3_consumer, monkeypatch):
    monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", SECRET)
    monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", "aiservice-v3")
    monkeypatch.setenv("PARENT_MEDIA_TICKET_CONSUMER_ID", v3_consumer.consumer_id)
    monkeypatch.setenv("PARENT_MEDIA_TICKET_BOT_ID", "ops")
    return v3_consumer


def make_app_client(db) -> TestClient:
    app = FastAPI()
    app.include_router(chat_bridge_router)
    app.include_router(parent_media_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _async_headers(key: str) -> dict:
    return {
        **AUTH,
        "X-Idempotency-Key": key,
        "X-Async": "true",
        "Prefer": "respond-async",
    }


def _stage_body(stage: str, key: str, **overrides) -> dict:
    body = _sync_body(stage=stage)
    body["idempotency_key"] = key
    body["requestId"] = str(uuid.uuid4())
    body["async"] = True
    body.update(overrides)
    return body


def _task(db, task_id) -> ParentMediaTask:
    db.expire_all()
    return db.query(ParentMediaTask).filter_by(task_id=task_id).one()


def _complete_chat(db, task_id, content, *, receipt="auto"):
    """用 worker 的真实 SQL 守卫函数模拟 Agent 回写（claim → mark_succeeded）。"""
    assert store_mod.claim_task(db, task_id) is True
    task = store_mod.fetch_task(db, task_id)
    req = task["request_payload"]
    if receipt == "auto":
        receipt = store_mod.build_chat_receipt(req, task_id)
    assert (
        store_mod.mark_succeeded(
            db, task_id, {"content": content, "mimeType": "text/plain"}, receipt
        )
        is True
    )


def _plan_json(page_count: int = 3) -> str:
    plan = _sync_body(stage="plan_review")["target"]["plan"]
    assert len(plan["pages"]) == page_count
    return json.dumps(plan, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 2. @3 严格形状
# ---------------------------------------------------------------------------


def _redigest(body: dict) -> dict:
    body["targetDigest"] = digest_of(body["target"])
    return body


@pytest.mark.unit
class TestStrictV3Shapes:
    def _plan_review(self) -> dict:
        return _sync_body(stage="plan_review")

    def test_baseline_accepts_all_four_stages(self):
        for stage in ("input_review", "planning", "plan_review", "post_review"):
            assert validate_sync_request(_sync_body(stage=stage)) == stage

    @pytest.mark.parametrize(
        "mutate",
        [
            # 非法 answer 结构
            lambda b: b["target"]["input"].__setitem__(
                "answer",
                {"unexpectedField": "test"},
            ),
            # factBasis 缺 boundaries
            lambda b: b["target"]["input"]["answer"]["factBasis"].pop("boundaries"),
            # 空白 body
            lambda b: b["target"]["input"]["answer"].__setitem__("body", "   "),
            # 未知输入字段
            lambda b: b["target"]["input"].__setitem__("childId", "c-1"),
        ],
    )
    def test_input_answer_must_be_v3(self, mutate):
        body = _sync_body(stage="planning")
        mutate(body)
        _redigest(body)
        with pytest.raises(Exception, match="invalid @3 sync request"):
            validate_sync_request(body)

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda p: p["pages"][0].__setitem__("unexpectedField", "test"),
            lambda p: p["pages"][0].__setitem__("curiosityPrompt", "?"),
            lambda p: p.__setitem__("continuityNotes", ["a"]),
            lambda p: p.__setitem__("continuityNotes", "  "),
            lambda p: p["coReading"].__setitem__("adultGuidance", ["a"]),
            lambda p: p["coReading"].__setitem__("conditions", {"k": "v"}),
            lambda p: p["coReading"].__setitem__("prompt", ""),
            lambda p: p["coReading"].pop("closing"),
            lambda p: p["pages"][1].__setitem__("pageNumber", 5),
            lambda p: p["pages"].pop(),  # 页数 != spec.pageCount
            lambda p: p.pop("learningGoal"),
        ],
    )
    def test_plan_must_be_v3(self, mutate):
        body = self._plan_review()
        mutate(body["target"]["plan"])
        _redigest(body)
        with pytest.raises(Exception, match="invalid @3 sync request"):
            validate_sync_request(body)

    def test_old_policy_version_not_accepted(self):
        body = _sync_body()
        body["policyVersion"] = "smartbaby.parent-media@1"
        with pytest.raises(Exception, match="policyVersion"):
            validate_sync_request(body)

    @pytest.mark.parametrize(
        "stage,extra",
        [
            ("planning", {"plan": {}}),  # 多出 plan
            ("input_review", {"render": {}}),
        ],
    )
    def test_target_shape_bound_to_stage(self, stage, extra):
        body = _sync_body(stage=stage)
        body["target"].update(extra)
        _redigest(body)
        with pytest.raises(Exception):
            validate_sync_request(body)

    def test_post_review_requires_render_and_probe_evidence(self):
        body = _sync_body(stage="post_review")
        body["target"].pop("probeEvidence")
        _redigest(body)
        with pytest.raises(Exception):
            validate_sync_request(body)

    def test_unknown_top_level_field_rejected(self):
        body = _sync_body()
        body["rogue"] = 1
        with pytest.raises(Exception, match="invalid @3 sync request"):
            validate_sync_request(body)

    def test_lax_type_coercion_rejected(self):
        body = _sync_body()
        body["revision"] = "0"
        with pytest.raises(Exception):
            validate_sync_request(body)

    def test_render_request_rejects_page_level_legacy_fields(self):
        body = build_storybook_request()
        body["target"]["plan"]["pages"][0]["curiosityPrompt"] = "?"
        body["targetDigest"] = digest_of(body["target"])
        with pytest.raises(Exception):
            ParentMediaRenderRequest.model_validate(body)

    def test_video_scene_contract_fields(self):
        from tests.test_parent_media_service import build_video_request

        request = ParentMediaRenderRequest.model_validate(build_video_request())
        assert request.target.plan.scenes[0].sceneNumber == 1


# ---------------------------------------------------------------------------
# 3. 双通道 202 / 轮询
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestAsyncAdmission:
    @pytest.mark.parametrize("path", ["/sync", "/api/v1/chat-bridge/sync"])
    @pytest.mark.parametrize(
        "stage", ["input_review", "planning", "plan_review", "post_review"]
    )
    def test_four_stages_202_ack_exact(self, v3_db, v3_env, path, stage):
        client = make_app_client(v3_db)
        key = f"v3-{stage}-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            path, json=_stage_body(stage, key), headers=_async_headers(key)
        )
        assert resp.status_code == 202
        ack = resp.json()
        assert set(ack) == {"task_id", "status", "poll_url"}
        assert ack["status"] == "queued"
        assert ack["poll_url"] == f"/api/v1/chat-bridge/tasks/{ack['task_id']}"
        assert resp.headers["Location"] == ack["poll_url"]
        # 同 task 轮询：queued 视图精确三字段
        obs = client.get(ack["poll_url"], headers=AUTH)
        assert obs.status_code == 200
        assert obs.json() == {
            "task_id": ack["task_id"],
            "status": "queued",
            "capability": CHAT_CAPABILITY_SYNC,
        }

    def test_202_returns_without_waiting_and_creates_ticket(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        key = "v3-ticket-1"
        resp = client.post(
            "/sync", json=_stage_body("planning", key), headers=_async_headers(key)
        )
        task = _task(v3_db, resp.json()["task_id"])
        assert task.status == "queued"
        ticket = (
            v3_db.query(ReceivedMessage)
            .filter_by(message_id=task.ticket_message_id)
            .one()
        )
        assert ticket.content["work"] == CHAT_CAPABILITY_SYNC
        assert ticket.status == "pending"

    def test_render_202_exact_and_strict_body(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body = build_storybook_request("v3-render-1")
        resp = client.post(
            "/api/v1/parent-media/tasks",
            json=body,
            headers=_async_headers("v3-render-1"),
        )
        assert resp.status_code == 202
        ack = resp.json()
        assert ack == {"task_id": ack["task_id"], "status": "queued"}
        # GET：render 观察 queued 只有 {task_id,status}
        obs = client.get(f"/api/v1/parent-media/tasks/{ack['task_id']}", headers=AUTH)
        assert obs.json() == {"task_id": ack["task_id"], "status": "queued"}
        # render body 带 async → 未知字段 422，且不新建任务
        before = v3_db.query(ParentMediaTask).count()
        bad = client.post(
            "/api/v1/parent-media/tasks",
            json={**build_storybook_request("v3-render-2"), "async": True},
            headers=_async_headers("v3-render-2"),
        )
        assert bad.status_code == 422
        assert v3_db.query(ParentMediaTask).count() == before

    def test_media_work_order_never_enters_chat_completions(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body = _sync_body()
        payload = {
            "model": body["model"],
            "messages": [{"role": "user", "content": "x"}],
            "stage": body["stage"],
            "target": body["target"],
            "policyVersion": body["policyVersion"],
        }
        before = v3_db.query(ParentMediaTask).count()
        resp = client.post("/v1/chat/completions", json=payload, headers=AUTH)
        assert resp.status_code == 422
        assert v3_db.query(ParentMediaTask).count() == before

    def test_header_body_key_mismatch_rejected_everywhere(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        before = v3_db.query(ParentMediaTask).count()
        for path in ("/sync", "/api/v1/chat-bridge/sync"):
            resp = client.post(
                path,
                json=_stage_body("planning", "body-key"),
                headers=_async_headers("header-key"),
            )
            assert resp.status_code == 422
        resp = client.post(
            "/api/v1/parent-media/tasks",
            json=build_storybook_request("body-key-r"),
            headers=_async_headers("header-key-r"),
        )
        assert resp.status_code == 422
        assert v3_db.query(ParentMediaTask).count() == before

    def test_video_admitted_with_single_task_and_ticket(self, v3_db, v3_env):
        from tests.test_parent_media_service import build_video_request

        client = make_app_client(v3_db)
        before = v3_db.query(ParentMediaTask).count()
        tickets_before = v3_db.query(ReceivedMessage).count()
        payload = build_video_request()
        resp = client.post(
            "/api/v1/parent-media/tasks",
            json=payload,
            headers=_async_headers(payload["idempotency_key"]),
        )
        assert resp.status_code == 202
        assert resp.json() == {"task_id": resp.json()["task_id"], "status": "queued"}
        assert v3_db.query(ParentMediaTask).count() == before + 1
        assert v3_db.query(ReceivedMessage).count() == tickets_before + 1
        task = (
            v3_db.query(ParentMediaTask).filter_by(task_id=resp.json()["task_id"]).one()
        )
        assert task.request_payload == payload and task.capability == "parent.video"
        replay = client.post(
            "/api/v1/parent-media/tasks",
            json=payload,
            headers=_async_headers(payload["idempotency_key"]),
        )
        assert replay.json() == resp.json() and replay.status_code == 202
        assert v3_db.query(ParentMediaTask).count() == before + 1
        assert v3_db.query(ReceivedMessage).count() == tickets_before + 1


# ---------------------------------------------------------------------------
# 4. 原始完整工单持久化 + 幂等 identity
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestFullRequestIdentity:
    def _post(self, client, body, key=None, path="/sync"):
        key = key or body["idempotency_key"]
        return client.post(path, json=body, headers=_async_headers(key))

    def test_original_request_persisted_verbatim(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body = _stage_body("plan_review", "v3-persist")
        task = _task(v3_db, self._post(client, body).json()["task_id"])
        wire = task.request_payload["wire"]
        # 内部路由 capability 不取代原业务 capability
        assert task.capability == CHAT_CAPABILITY_SYNC
        assert task.request_payload["capability"] == CHAT_CAPABILITY_SYNC
        assert wire["capability"] == "parent.storybook"
        for field in (
            "schemaVersion",
            "requestId",
            "idempotency_key",
            "stage",
            "revision",
            "model",
            "policyVersion",
            "promptVersion",
            "instructions",
            "targetDigest",
            "target",
            "revisionInstructions",
            "provenance",
            "limits",
        ):
            assert wire[field] == body[field], field
        assert "async" not in wire  # 传输字段不进 identity
        assert task.request_digest == digest_of(wire)

    def test_same_key_same_payload_returns_same_task_even_after_completion(
        self, v3_db, v3_env
    ):
        client = make_app_client(v3_db)
        body = _stage_body("planning", "v3-replay")
        first = self._post(client, body).json()
        # 即使任务已终态，重放仍是 202 queued 确认 + 原 task_id
        _complete_chat(v3_db, first["task_id"], _plan_json())
        again = self._post(client, body)
        assert again.status_code == 202
        assert again.json() == first
        # 兼容同步与异步重发同一 key/payload（去掉 async）也是同一 identity
        no_async = {k: v for k, v in body.items() if k != "async"}
        replay = self._post(client, no_async)
        assert replay.json()["task_id"] == first["task_id"]
        assert (
            v3_db.query(ParentMediaTask).filter_by(idempotency_key="v3-replay").count()
            == 1
        )
        assert (
            v3_db.query(ReceivedMessage)
            .filter_by(message_type="chat_workorder", content=None)
            .count()
            == 0
        )

    @pytest.mark.parametrize(
        "field,mutate",
        [
            ("revision", lambda b: b.__setitem__("revision", 1)),
            ("model", lambda b: b.__setitem__("model", "other-model")),
            (
                "promptVersion",
                lambda b: b.__setitem__("promptVersion", "other.prompt@2"),
            ),
            ("instructions", lambda b: b.__setitem__("instructions", "different")),
            (
                "revisionInstructions",
                lambda b: b.__setitem__("revisionInstructions", ["x"]),
            ),
            ("provenance", lambda b: b.__setitem__("provenance", "synthetic_fixture")),
            (
                "limits.maxAssetBytes",
                lambda b: b["limits"].__setitem__("maxAssetBytes", 2000000),
            ),
            (
                "limits.maxTextLength",
                lambda b: b["limits"].__setitem__("maxTextLength", 100),
            ),
            ("requestId", lambda b: b.__setitem__("requestId", str(uuid.uuid4()))),
            (
                "target",
                lambda b: (
                    b["target"]["input"].__setitem__("questionCore", "另一个问题"),
                    b.__setitem__("targetDigest", digest_of(b["target"])),
                ),
            ),
            ("stage", None),
        ],
    )
    def test_same_key_changed_payload_is_409_and_original_untouched(
        self, v3_db, v3_env, field, mutate
    ):
        client = make_app_client(v3_db)
        base = _stage_body("planning", f"v3-409-{field}")
        first = self._post(client, base).json()
        tickets = v3_db.query(ReceivedMessage).count()
        changed = copy.deepcopy(base)
        if field == "stage":
            changed = _stage_body("input_review", base["idempotency_key"])
            changed["requestId"] = base["requestId"]
        else:
            mutate(changed)
        resp = self._post(client, changed)
        assert resp.status_code == 409, (field, resp.text)
        assert v3_db.query(ReceivedMessage).count() == tickets
        original = _task(v3_db, first["task_id"])
        assert original.status == "queued"
        assert original.request_payload["wire"]["requestId"] == base["requestId"]

    def test_render_changed_fields_409(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        base = build_storybook_request("v3-r409")
        first = client.post(
            "/api/v1/parent-media/tasks", json=base, headers=_async_headers("v3-r409")
        )
        assert first.status_code == 202
        variants = {}
        v = copy.deepcopy(base)
        v["revision"] = 1
        variants["revision"] = v
        v = copy.deepcopy(base)
        v["instructions"] = "other"
        variants["instructions"] = v
        v = copy.deepcopy(base)
        v["model"] = "gemini-image"
        variants["model"] = v
        v = copy.deepcopy(base)
        v["limits"]["maxAssetBytes"] = 2000000
        variants["limits"] = v
        v = copy.deepcopy(base)
        v["target"]["plan"]["pages"][0]["text"] = "不同的文字"
        v["targetDigest"] = digest_of(v["target"])
        variants["target"] = v
        for name, variant in variants.items():
            resp = client.post(
                "/api/v1/parent-media/tasks",
                json=variant,
                headers=_async_headers("v3-r409"),
            )
            assert resp.status_code == 409, name
        assert (
            v3_db.query(ParentMediaTask).filter_by(idempotency_key="v3-r409").count()
            == 1
        )

    def test_same_key_different_route_is_409(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        first = client.post(
            "/v1/chat/completions",
            json={
                "model": "gemini-pro",
                "messages": [{"role": "user", "content": "x"}],
            },
            headers={**AUTH, "X-Idempotency-Key": "shared-key", "X-Async": "true"},
        )
        assert first.status_code == 202
        resp = self._post(client, _stage_body("planning", "shared-key"))
        assert resp.status_code == 409

    def test_legacy_historical_task_replays_without_rewrite(self, v3_db, v3_env):
        """历史任务（无 wire、旧摘要算法）：同 payload 重放原任务，摘要/payload 不被改写。"""
        from src.services.chat_bridge_service import _legacy_request_payload

        client = make_app_client(v3_db)
        body = _stage_body("planning", "v3-legacy")
        stage = validate_sync_request(body, admit=False)
        specs = build_sync_specs(body, stage)
        legacy_payload = _legacy_request_payload(
            CHAT_CAPABILITY_SYNC,
            body["model"],
            specs,
            stage,
            body["provenance"],
            currency="CNY",
            raw_request=body,
        )
        legacy = ParentMediaTask(
            task_id="pmt_legacy_hist",
            principal="aiservice-v3",
            idempotency_key="v3-legacy",
            request_digest=legacy_digest_of(legacy_payload),
            status="succeeded",
            capability=CHAT_CAPABILITY_SYNC,
            request_payload=legacy_payload,
        )
        v3_db.add(legacy)
        v3_db.commit()
        before = (
            legacy.request_digest,
            json.dumps(legacy.request_payload, sort_keys=True),
        )
        resp = self._post(client, body)
        assert resp.status_code == 202 and resp.json()["task_id"] == "pmt_legacy_hist"
        assert (
            v3_db.query(ParentMediaTask).filter_by(idempotency_key="v3-legacy").count()
            == 1
        )
        row = _task(v3_db, "pmt_legacy_hist")
        assert (
            row.request_digest,
            json.dumps(row.request_payload, sort_keys=True),
        ) == before
        assert "wire" not in row.request_payload
        # 历史任务仍对不同 payload 判 409
        changed = copy.deepcopy(body)
        changed["instructions"] = "changed"
        assert self._post(client, changed).status_code == 409

    def test_legacy_render_task_with_old_digest_replays(self, v3_db, v3_env):
        body = build_storybook_request("v3-legacy-render")
        request = ParentMediaRenderRequest.model_validate(body)
        payload = request.model_dump(mode="json", exclude_none=True)
        v3_db.add(
            ParentMediaTask(
                task_id="pmt_legacy_render",
                principal="aiservice-v3",
                idempotency_key="v3-legacy-render",
                request_digest=legacy_digest_of(payload),
                status="queued",
                capability="parent.storybook",
                request_payload=payload,
            )
        )
        v3_db.commit()
        client = make_app_client(v3_db)
        resp = client.post(
            "/api/v1/parent-media/tasks",
            json=body,
            headers=_async_headers("v3-legacy-render"),
        )
        assert resp.status_code == 202 and resp.json()["task_id"] == "pmt_legacy_render"


# ---------------------------------------------------------------------------
# 5. 504 恢复：兼容同步超时保留 task，后台继续，观察原 task
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestSync504Recovery:
    @pytest.fixture
    def fast_timeout(self, monkeypatch):
        real = chat_bridge_api.await_chat_task

        async def short(db, config, task_id):
            return await real(
                db,
                replace(config, timeout_seconds=0.05, poll_interval_seconds=0.01),
                task_id,
            )

        monkeypatch.setattr(chat_bridge_api, "await_chat_task", short)

    def test_504_headers_consistent_and_original_task_observed(
        self, v3_db, v3_env, fast_timeout
    ):
        client = make_app_client(v3_db)
        body = _stage_body("planning", "v3-504")
        del body["async"]  # 兼容同步通道
        resp = client.post(
            "/sync", json=body, headers={**AUTH, "X-Idempotency-Key": "v3-504"}
        )
        assert resp.status_code == 504
        task_id = resp.headers["X-Task-ID"]
        poll = resp.headers["X-Poll-URL"]
        assert (
            poll == resp.headers["Location"] == f"/api/v1/chat-bridge/tasks/{task_id}"
        )
        # 后台任务仍排队/继续：没有新建执行
        assert _task(v3_db, task_id).status == "queued"
        assert (
            v3_db.query(ParentMediaTask).filter_by(idempotency_key="v3-504").count()
            == 1
        )
        # Agent 稍后完成 → 观察原 task 得到成功终态
        _complete_chat(v3_db, task_id, _plan_json())
        obs = client.get(poll, headers=AUTH).json()
        assert obs["status"] == "succeeded" and obs["task_id"] == task_id
        # 同 key 同 payload 重发（异步）仍是原 task，不新建
        again = client.post(
            "/sync", json={**body, "async": True}, headers=_async_headers("v3-504")
        )
        assert again.json()["task_id"] == task_id
        assert (
            v3_db.query(ParentMediaTask).filter_by(idempotency_key="v3-504").count()
            == 1
        )
        assert (
            v3_db.query(ReceivedMessage)
            .filter_by(message_id=_task(v3_db, task_id).ticket_message_id)
            .count()
            == 1
        )

    def test_compat_sync_success_uses_same_projection_as_get(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body = _stage_body("planning", "v3-compat-ok")
        del body["async"]
        key = "v3-compat-ok"
        # 先异步提交并完成，再用兼容同步重发 → 立即得到与 GET 相同的 result envelope
        first = client.post(
            "/sync", json={**body, "async": True}, headers=_async_headers(key)
        )
        _complete_chat(v3_db, first.json()["task_id"], _plan_json())
        resp = client.post(
            "/sync", json=body, headers={**AUTH, "X-Idempotency-Key": key}
        )
        assert resp.status_code == 200
        obs = client.get(first.json()["poll_url"], headers=AUTH).json()
        assert resp.json() == obs["result"]


# ---------------------------------------------------------------------------
# 6. 结果 / 账单绑定、终态不可变、GET 只读
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestResultAndReceiptBinding:
    def _submit(self, client, stage="planning", key=None):
        key = key or f"v3-bind-{uuid.uuid4().hex[:8]}"
        body = _stage_body(stage, key)
        resp = client.post("/sync", json=body, headers=_async_headers(key))
        return body, resp.json()

    def test_success_envelope_bound_to_request(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body, ack = self._submit(client)
        _complete_chat(v3_db, ack["task_id"], _plan_json())
        view = client.get(ack["poll_url"], headers=AUTH).json()
        assert "responseMetadata" in view
        assert "receipt" not in view
        assert set(view) == {
            "task_id",
            "status",
            "capability",
            "stage",
            "output",
            "content_chars",
            "result",
            "responseMetadata",
        }
        assert view["status"] == "succeeded" and view["stage"] == "planning"
        result = view["result"]
        assert set(result) == {
            "schemaVersion",
            "requestId",
            "targetDigest",
            "status",
            "output",
            "provenance",
            "responseMetadata",
        }
        assert "receipt" not in result
        assert result["requestId"] == body["requestId"]
        assert result["targetDigest"] == body["targetDigest"]
        assert result["provenance"] == body["provenance"]
        assert result["status"] == "succeeded"
        assert (
            result["output"] == view["output"]
            and result["responseMetadata"] == view["responseMetadata"]
        )
        meta = view["responseMetadata"]
        assert set(meta) == {"model", "responseId"}
        assert meta["model"] == body["model"]

    def test_missing_receipt_is_not_fabricated(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        _, ack = self._submit(client)
        assert store_mod.claim_task(v3_db, ack["task_id"])
        # 手工写成功但不带元数据
        v3_db.execute(
            text(
                "UPDATE parent_media_tasks SET status='succeeded', result_payload=:r,"
                " terminal_at=now() WHERE task_id=:t"
            ),
            {"r": json.dumps({"content": _plan_json()}), "t": ack["task_id"]},
        )
        v3_db.commit()
        view = client.get(ack["poll_url"], headers=AUTH).json()
        assert view["status"] == "failed"
        assert view["error"]["code"] == "RECEIPT_UNAVAILABLE"
        assert "responseMetadata" not in view and "result" not in view

    @pytest.mark.parametrize(
        "bad_receipt",
        [
            {"model": "not-the-model", "responseId": "r1"},
            {"model": "gemini-pro", "responseId": ""},
            {"model": "", "responseId": "r1"},
            {"model": "gemini-pro"},
            {"responseId": "r1"},
        ],
    )
    def test_receipt_must_bind_model_currency_and_shape(
        self, v3_db, v3_env, bad_receipt
    ):
        client = make_app_client(v3_db)
        _, ack = self._submit(client)
        _complete_chat(v3_db, ack["task_id"], _plan_json(), receipt=bad_receipt)
        view = client.get(ack["poll_url"], headers=AUTH).json()
        assert view["status"] == "failed" and "responseMetadata" not in view

    def test_review_target_digest_must_bind_request(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body, ack = self._submit(client, stage="plan_review")
        review = {
            "stage": "plan_review",
            "kind": "parent.storybook",
            "targetDigest": "sha256:" + "0" * 64,  # 绑到别的 target
            "verdict": "pass",
            "checks": [
                {
                    "criterion": "c",
                    "verdict": "pass",
                    "evidence": [{"pointer": "/plan/title", "reason": "ok"}],
                }
            ],
            "revisionInstructions": [],
        }
        _complete_chat(v3_db, ack["task_id"], json.dumps(review))
        view = client.get(ack["poll_url"], headers=AUTH).json()
        assert view["status"] == "failed"
        assert view["error"]["code"] == "OUTPUT_VALIDATION_FAILED"
        assert "receipt" not in view
        assert set(view) == {
            "task_id",
            "status",
            "capability",
            "error",
            "responseMetadata",
            "result",
        }
        assert view["result"]["status"] == "failed" and view["result"]["output"] is None
        assert "receipt" not in view["result"]
        assert view["result"]["responseMetadata"] == view["responseMetadata"]
        assert view["result"]["requestId"] == body["requestId"]
        assert view["result"]["targetDigest"] == body["targetDigest"]
        assert view["result"]["provenance"] == body["provenance"]
        # 绑定正确时通过
        review["targetDigest"] = body["targetDigest"]
        _, ack2 = self._submit(client, stage="plan_review")
        # ack2 的 targetDigest 与 body 相同（同一 target），可直接复用
        _complete_chat(v3_db, ack2["task_id"], json.dumps(review))
        assert (
            client.get(ack2["poll_url"], headers=AUTH).json()["status"] == "succeeded"
        )

    def test_failed_without_complete_receipt_omits_receipt_and_result(
        self, v3_db, v3_env
    ):
        client = make_app_client(v3_db)
        _, ack = self._submit(client)
        assert store_mod.claim_task(v3_db, ack["task_id"])
        assert store_mod.mark_failed(v3_db, ack["task_id"], "CHAT_FAILED", "boom")
        # provenance=real：不是测试线，mark_failed 不得写零价回执
        view = client.get(ack["poll_url"], headers=AUTH).json()
        assert "receipt" not in view
        assert "responseMetadata" not in view
        assert view == {
            "task_id": ack["task_id"],
            "status": "failed",
            "capability": CHAT_CAPABILITY_SYNC,
            "error": {"code": "CHAT_FAILED", "message": "boom"},
        }

    def test_failed_with_known_receipt_carries_bound_failed_envelope(
        self, v3_db, v3_env
    ):
        client = make_app_client(v3_db)
        key = "v3-fail-known"
        body = _stage_body("planning", key, provenance="synthetic_fixture")
        ack = client.post("/sync", json=body, headers=_async_headers(key)).json()
        assert store_mod.claim_task(v3_db, ack["task_id"])
        assert store_mod.mark_failed(v3_db, ack["task_id"], "CHAT_FAILED", "boom")
        view = client.get(ack["poll_url"], headers=AUTH).json()
        assert "receipt" not in view
        assert set(view) == {
            "task_id",
            "status",
            "capability",
            "error",
            "responseMetadata",
            "result",
        }
        assert view["responseMetadata"]["model"] == body["model"]
        assert "receipt" not in view["result"]
        assert view["result"] == {
            "schemaVersion": 1,
            "requestId": body["requestId"],
            "targetDigest": body["targetDigest"],
            "status": "failed",
            "output": None,
            "provenance": "synthetic_fixture",
            "responseMetadata": view["responseMetadata"],
        }

    def test_get_is_read_only_and_idempotent(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        _, ack = self._submit(client)
        _complete_chat(v3_db, ack["task_id"], _plan_json())
        tickets = v3_db.query(ReceivedMessage).count()
        snap = lambda: (  # noqa: E731
            lambda t: (
                t.status,
                t.updated_at,
                t.terminal_at,
                t.receipt_payload,
                t.result_payload,
            )
        )(_task(v3_db, ack["task_id"]))
        before = snap()
        views = [client.get(ack["poll_url"], headers=AUTH).json() for _ in range(3)]
        assert views[0] == views[1] == views[2]
        assert snap() == before
        assert v3_db.query(ReceivedMessage).count() == tickets

    def test_terminal_state_immutable(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        _, ack = self._submit(client)
        _complete_chat(v3_db, ack["task_id"], _plan_json())
        first = client.get(ack["poll_url"], headers=AUTH).json()
        assert store_mod.claim_task(v3_db, ack["task_id"]) is False
        assert (
            store_mod.mark_failed(v3_db, ack["task_id"], "CHAT_FAILED", "late") is False
        )
        assert (
            store_mod.mark_succeeded(
                v3_db,
                ack["task_id"],
                {"content": "other"},
                {"model": "gemini-pro", "responseId": "x"},
            )
            is False
        )
        assert client.get(ack["poll_url"], headers=AUTH).json() == first
        # failed 终态同样不可变
        _, ack2 = self._submit(client)
        assert store_mod.claim_task(v3_db, ack2["task_id"])
        assert store_mod.mark_failed(v3_db, ack2["task_id"], "CHAT_FAILED", "x")
        assert (
            store_mod.mark_succeeded(
                v3_db,
                ack2["task_id"],
                {"content": "y"},
                {"model": "gemini-pro", "responseId": "x"},
            )
            is False
        )
        assert client.get(ack2["poll_url"], headers=AUTH).json()["status"] == "failed"

    def test_render_view_bindings(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        body = build_storybook_request("v3-render-bind")
        ack = client.post(
            "/api/v1/parent-media/tasks",
            json=body,
            headers=_async_headers("v3-render-bind"),
        ).json()
        url = f"/api/v1/parent-media/tasks/{ack['task_id']}"
        assert store_mod.claim_task(v3_db, ack["task_id"])
        assert client.get(url, headers=AUTH).json() == {
            "task_id": ack["task_id"],
            "status": "running",
        }
        result = {
            "assets": [
                {"slot": "page:1", "mimeType": "image/png", "dataBase64": "AAAA"}
            ],
            "captions": [],
        }
        meta = {"model": body["model"], "responseId": "synthetic:x"}
        assert store_mod.mark_succeeded(v3_db, ack["task_id"], result, meta)
        view = client.get(url, headers=AUTH).json()
        assert view == {
            "task_id": ack["task_id"],
            "status": "succeeded",
            "result": result,
            "responseMetadata": meta,
        }
        # 元数据模型不一致 → 不暴露，观察为 failed（不嵌套 sync envelope）
        v3_db.execute(
            text(
                "UPDATE parent_media_tasks SET response_metadata=:r, receipt_payload=:r WHERE task_id=:t"
            ),
            {"r": json.dumps({**meta, "model": "other"}), "t": ack["task_id"]},
        )
        v3_db.commit()
        view = client.get(url, headers=AUTH).json()
        assert (
            view["status"] == "failed"
            and "responseMetadata" not in view
            and "result" not in view
        )


# ---------------------------------------------------------------------------
# 7. principal 隔离
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestPrincipalIsolation:
    def test_other_principal_cannot_observe_or_collide(
        self, v3_db, v3_env, monkeypatch
    ):
        client = make_app_client(v3_db)
        key = "v3-iso"
        ack = client.post(
            "/sync", json=_stage_body("planning", key), headers=_async_headers(key)
        ).json()
        r_ack = client.post(
            "/api/v1/parent-media/tasks",
            json=build_storybook_request("v3-iso-r"),
            headers=_async_headers("v3-iso-r"),
        ).json()

        monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", "someone-else")
        assert client.get(ack["poll_url"], headers=AUTH).status_code == 404
        assert (
            client.get(
                f"/api/v1/parent-media/tasks/{r_ack['task_id']}", headers=AUTH
            ).status_code
            == 404
        )
        # 同 key 在另一个 principal 下是全新任务，不是 409，也不是别人的 task
        other = client.post(
            "/sync", json=_stage_body("planning", key), headers=_async_headers(key)
        )
        assert other.status_code == 202 and other.json()["task_id"] != ack["task_id"]

    def test_unknown_task_404_and_auth_required(self, v3_db, v3_env):
        client = make_app_client(v3_db)
        assert (
            client.get("/api/v1/chat-bridge/tasks/pmt_nope", headers=AUTH).status_code
            == 404
        )
        assert (
            client.get(
                "/api/v1/chat-bridge/tasks/pmt_nope",
                headers={"Authorization": "Bearer wrong"},
            ).status_code
            == 401
        )


# ---------------------------------------------------------------------------
# 8. 并发 / 丢确认 / 重启 —— 独立会话（真实提交到临时库，结束后清理）
# ---------------------------------------------------------------------------


@pytest.fixture
def committed_env(db_engine, monkeypatch):
    """真实提交的 consumer + 清理（多线程会话看不到 savepoint 里的数据）。"""
    factory = sessionmaker(bind=db_engine)
    setup = factory()
    consumer = Consumer(
        name=f"svc-v3-conc-{uuid.uuid4().hex[:6]}",
        type="agent",
        owner_name="ops",
        owner_email="ops@example.com",
        permissions=[],
    )
    setup.add(consumer)
    setup.commit()
    principal = f"conc-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", principal)
    monkeypatch.setenv("PARENT_MEDIA_TICKET_CONSUMER_ID", consumer.consumer_id)
    monkeypatch.setenv("PARENT_MEDIA_TICKET_BOT_ID", "ops")
    try:
        yield factory, consumer.consumer_id, principal
    finally:
        cleanup = factory()
        tasks = cleanup.query(ParentMediaTask).filter_by(principal=principal).all()
        ticket_ids = [t.ticket_message_id for t in tasks if t.ticket_message_id]
        for task in tasks:
            cleanup.delete(task)
        if ticket_ids:
            cleanup.query(ReceivedMessage).filter(
                ReceivedMessage.message_id.in_(ticket_ids)
            ).delete(synchronize_session=False)
        cleanup.query(Consumer).filter_by(consumer_id=consumer.consumer_id).delete()
        cleanup.commit()
        cleanup.close()
        setup.close()


def _run_threads(n, fn):
    results = [None] * n
    barrier = threading.Barrier(n)

    def runner(i):
        barrier.wait()
        try:
            results[i] = ("ok", fn(i))
        except Exception as exc:  # noqa: BLE001
            results[i] = ("err", exc)

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


@pytest.mark.integration
class TestConcurrencyAndRecovery:
    def _submit_sync(self, factory, body):
        db = factory()
        try:
            config = ChatBridgeConfig.from_env()
            stage = validate_sync_request(body, admit=False)
            task, created = submit_chat_task(
                db,
                config,
                capability=CHAT_CAPABILITY_SYNC,
                model=body["model"],
                brief="x",
                specs=build_sync_specs(body, stage),
                stage=stage,
                provenance=body["provenance"],
                currency=(body.get("limits") or {}).get("currency", "CNY"),
                raw_request=body,
            )
            return task.task_id, created
        finally:
            db.close()

    def test_concurrent_same_key_same_payload_single_task_and_ticket(
        self, committed_env
    ):
        factory, consumer_id, principal = committed_env
        body = _stage_body("planning", f"conc-{principal}")
        results = _run_threads(8, lambda i: self._submit_sync(factory, body))
        assert all(kind == "ok" for kind, _ in results), results
        ids = {value[0] for _, value in results}
        assert len(ids) == 1
        assert sum(1 for _, value in results if value[1]) == 1  # 仅一个真正创建
        check = factory()
        assert check.query(ParentMediaTask).filter_by(principal=principal).count() == 1
        assert (
            check.query(ReceivedMessage).filter_by(consumer_id=consumer_id).count() == 1
        )
        check.close()

    def test_concurrent_same_key_different_payload_one_winner_rest_409(
        self, committed_env
    ):
        factory, consumer_id, principal = committed_env
        key = f"conc-diff-{principal}"
        bodies = []
        for i in range(6):
            b = _stage_body("planning", key)
            b["instructions"] = f"variant-{i}"
            bodies.append(b)
        results = _run_threads(6, lambda i: self._submit_sync(factory, bodies[i]))
        wins = [r for kind, r in results if kind == "ok" and r[1]]
        conflicts = [
            r
            for kind, r in results
            if kind == "err" and isinstance(r, ChatBridgeConflictError)
        ]
        assert len(wins) == 1 and len(conflicts) == 5, results
        check = factory()
        assert check.query(ParentMediaTask).filter_by(principal=principal).count() == 1
        assert (
            check.query(ReceivedMessage).filter_by(consumer_id=consumer_id).count() == 1
        )
        check.close()

    def test_lost_ack_and_restart_resubmit_returns_original_task(self, committed_env):
        factory, consumer_id, principal = committed_env
        body = _stage_body("planning", f"lost-{principal}")
        first_id, created = self._submit_sync(factory, body)
        assert created
        # 「重启」：全新会话/配置对象重发同 key 同 payload（丢确认恢复）
        for _ in range(3):
            again_id, created_again = self._submit_sync(factory, copy.deepcopy(body))
            assert again_id == first_id and created_again is False
        # 即使 worker 已完成并终态，重发仍返回原 task
        db = factory()
        assert store_mod.claim_task(db, first_id)
        db.close()
        again_id, created_again = self._submit_sync(factory, copy.deepcopy(body))
        assert again_id == first_id and created_again is False
        check = factory()
        assert check.query(ParentMediaTask).filter_by(principal=principal).count() == 1
        assert (
            check.query(ReceivedMessage).filter_by(consumer_id=consumer_id).count() == 1
        )
        check.close()

    def test_render_concurrent_same_key_single_task(self, committed_env):
        factory, consumer_id, principal = committed_env
        request = ParentMediaRenderRequest.model_validate(
            build_storybook_request(f"rconc-{principal}")
        )

        def submit(_):
            db = factory()
            try:
                task, created = submit_render_task(
                    db, ParentMediaConfig.from_env(), request
                )
                return task.task_id, created
            finally:
                db.close()

        results = _run_threads(8, submit)
        assert all(kind == "ok" for kind, _ in results), results
        assert len({value[0] for _, value in results}) == 1
        assert sum(1 for _, value in results if value[1]) == 1
        check = factory()
        assert (
            check.query(ReceivedMessage).filter_by(consumer_id=consumer_id).count() == 1
        )
        check.close()

    def test_render_changed_payload_conflicts_across_sessions(self, committed_env):
        factory, _, principal = committed_env
        base = build_storybook_request(f"rconf-{principal}")
        db = factory()
        submit_render_task(
            db,
            ParentMediaConfig.from_env(),
            ParentMediaRenderRequest.model_validate(base),
        )
        db.close()
        changed = copy.deepcopy(base)
        changed["revision"] = 2
        db = factory()
        with pytest.raises(ParentMediaConflictError):
            submit_render_task(
                db,
                ParentMediaConfig.from_env(),
                ParentMediaRenderRequest.model_validate(changed),
            )
        db.close()

    def test_concurrent_worker_claim_exactly_one_winner(self, committed_env):
        factory, _, principal = committed_env
        task_id, _ = self._submit_sync(
            factory, _stage_body("planning", f"claim-{principal}")
        )

        def claim(_):
            db = factory()
            try:
                return store_mod.claim_task(db, task_id)
            finally:
                db.close()

        results = _run_threads(8, claim)
        assert [value for _, value in results].count(True) == 1

    def test_concurrent_terminal_writes_only_one_lands(self, committed_env):
        factory, _, principal = committed_env
        task_id, _ = self._submit_sync(
            factory, _stage_body("planning", f"term-{principal}")
        )
        db = factory()
        assert store_mod.claim_task(db, task_id)
        db.close()
        receipt = {"model": "gemini-pro", "responseId": "r:1"}

        def write(i):
            d = factory()
            try:
                if i % 2:
                    return store_mod.mark_succeeded(
                        d, task_id, {"content": f"v{i}"}, receipt
                    )
                return store_mod.mark_failed(d, task_id, "CHAT_FAILED", "x")
            finally:
                d.close()

        results = _run_threads(8, write)
        assert [value for _, value in results].count(True) == 1


# ---------------------------------------------------------------------------
# 16. 非财务协议专属合规验证（AIService 费用清理契约回归）
# ---------------------------------------------------------------------------


class TestNonfinancialContractCompliance:
    """验证 RenderLimits 剔除财务字段、ProbeEvidenceItem 强校验、ResponseMetadata 持久化与规范。"""

    def test_render_limits_rejects_financial_fields(self):
        from pydantic import ValidationError

        from src.services.parent_media_contracts import RenderLimits

        # 合法 limits 仅允许 maxAssetBytes, maxTotalAssetBytes, maxTextLength
        valid_limits = RenderLimits(
            maxAssetBytes=1048576, maxTotalAssetBytes=5242880, maxTextLength=1000
        )
        assert valid_limits.maxAssetBytes == 1048576

        # 传入 maxAmount 应被 extra='forbid' 拒绝
        with pytest.raises(ValidationError) as exc_info:
            RenderLimits(maxAmount="100", maxAssetBytes=1048576)
        assert "extra_forbidden" in str(
            exc_info.value
        ) or "Extra inputs are not permitted" in str(exc_info.value)

        # 传入 currency 应被 extra='forbid' 拒绝
        with pytest.raises(ValidationError) as exc_info:
            RenderLimits(currency="CNY", maxAssetBytes=1048576)
        assert "extra_forbidden" in str(
            exc_info.value
        ) or "Extra inputs are not permitted" in str(exc_info.value)

    def test_post_review_target_probe_evidence_must_be_item_list(self):
        from pydantic import ValidationError

        from src.services.parent_media_contracts import PostReviewTarget
        from tests.test_chat_bridge import _valid_target

        # 准备基准 target
        base_target = _valid_target(with_plan=True, page_count=1)

        # 旧版 dict 形式必须报错 (期望 List[ProbeEvidenceItem])
        bad_target_dict = copy.deepcopy(base_target)
        bad_target_dict["render"] = {"assets": [], "captions": []}
        bad_target_dict["probeEvidence"] = {"page:1": {"sha256": "abc"}}
        with pytest.raises(ValidationError) as exc_info:
            PostReviewTarget.model_validate(bad_target_dict)
        assert "probeEvidence" in str(exc_info.value)

        # 正确构造 List[ProbeEvidenceItem]
        valid_item = {
            "slot": "page:1",
            "sha256": "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "byteLength": 1024,
            "width": 512,
            "height": 512,
            "codec": "png",
        }
        good_target_dict = copy.deepcopy(base_target)
        good_target_dict["render"] = {"assets": [], "captions": []}
        good_target_dict["probeEvidence"] = [valid_item]
        target = PostReviewTarget.model_validate(good_target_dict)
        assert len(target.probeEvidence) == 1
        assert target.probeEvidence[0].slot == "page:1"

    def test_response_metadata_validation_and_id_pattern(self):
        from src.services.parent_media_contracts import response_metadata_is_complete

        # 合法 responseId 满足 ^[A-Za-z0-9][A-Za-z0-9:._/-]{0,159}$
        valid_meta = {
            "model": "gemini-2.5-flash",
            "responseId": "gemini:pmt_abc-123.456",
        }
        assert response_metadata_is_complete(valid_meta, model="gemini-2.5-flash")

        # model 不匹配时拒绝
        assert not response_metadata_is_complete(valid_meta, model="gemini-other")

        # responseId 非法字符拒绝
        invalid_meta = {"model": "gemini-2.5-flash", "responseId": "bad id with space"}
        assert not response_metadata_is_complete(invalid_meta, model="gemini-2.5-flash")

        # 缺少必要字段拒绝
        assert not response_metadata_is_complete({"model": "gemini-2.5-flash"})
        assert not response_metadata_is_complete({"responseId": "resp_123"})

    def test_chat_task_persists_response_metadata_consistently(self, committed_env):
        factory, _, principal = committed_env
        body = _sync_body("planning")
        body["idempotency_key"] = f"idem-meta-{principal}"

        # 提交 chat 任务
        db = factory()
        config = ChatBridgeConfig.from_env()
        stage = validate_sync_request(body, admit=False)
        task, _ = submit_chat_task(
            db,
            config,
            capability=CHAT_CAPABILITY_SYNC,
            model=body["model"],
            brief="meta-test",
            specs=build_sync_specs(body, stage),
            stage=stage,
            provenance=body["provenance"],
            currency=(body.get("limits") or {}).get("currency", "CNY"),
            raw_request=body,
        )
        task_id = task.task_id
        db.close()

        # worker 认领并写回（提供合法的 planning JSON 输出）
        db = factory()
        assert store_mod.claim_task(db, task_id)
        valid_plan = {
            "title": "天上为什么会有冰",
            "learningGoal": "理解冰雹成因",
            "visualStyle": "水彩手绘",
            "characters": [{"id": "c1", "description": "小朋友"}],
            "continuityNotes": "环境一致，光照安全",
            "coReading": {
                "closing": "合上绘本",
                "prompt": "提问孩子",
                "adultGuidance": "指导",
                "conditions": "安全",
            },
            "pages": [
                {
                    "pageNumber": i,
                    "text": f"第{i}页正文",
                    "visualPrompt": f"第{i}页画面",
                    "characterIds": ["c1"],
                }
                for i in range(1, 4)
            ],
        }
        metadata = {"model": body["model"], "responseId": f"gemini:{task_id}"}
        assert store_mod.mark_succeeded(
            db, task_id, {"content": json.dumps(valid_plan)}, metadata
        )
        db.close()

        # 验证第一次 GET 查询到的 responseMetadata
        db = factory()
        view1 = get_chat_task_view(db, principal, task_id)
        db.close()
        assert view1 is not None
        assert view1["status"] == "succeeded"
        assert view1["responseMetadata"] == metadata
        assert view1["result"]["responseMetadata"] == metadata

        # 验证多次 GET 重放时 responseMetadata 严格稳定一致（来源持久化而非临时生成）
        db = factory()
        view2 = get_chat_task_view(db, principal, task_id)
        db.close()
        assert view2 is not None
        assert view2["responseMetadata"] == view1["responseMetadata"]
        assert (
            view2["result"]["responseMetadata"] == view1["result"]["responseMetadata"]
        )
