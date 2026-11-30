"""Real loopback Gateway HTTP + disposable PostgreSQL + frozen AI transport.

The responder is explicitly deterministic synthetic test code, not a daemon,
external agent, Gemini generation, or production-media readiness evidence.
Run with GW_MEDIA4_ISOLATED_TEST=1, TEST_DATABASE_URL pointing at a newly
created isolated instance, and GW_MEDIA4_AI_SOURCE at immutable bbdf64 checkout.
"""

import base64
import copy
import hashlib
import io
import json
import os
import socket
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from agent.media_worker import store
from agent.media_worker.assets import build_result
from src.api.v1.chat_bridge import router as chat_router
from src.api.v1.parent_media import router as media_router
from src.core.database import Base, get_db
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask
from src.models.received_message import ReceivedMessage
from src.services.parent_media_contracts import digest_of
from tests.test_parent_media_v4_conformance import fixture, request_v4

pytestmark = pytest.mark.integration
AI_SHA = "bbdf64b613eef9b488036e7c69f8957696997a25"


@pytest.fixture(scope="module")
def live_gateway(tmp_path_factory):
    # No fallback to any historical/dev/production DB. Missing prerequisites
    # are errors, not silent skips or a TestClient substitution.
    assert (
        os.environ.get("GW_MEDIA4_ISOLATED_TEST") == "1"
    ), "INCOMPLETE: isolated DB marker required"
    db_url = os.environ.get("TEST_DATABASE_URL", "")
    parsed = make_url(db_url)
    assert (
        parsed.host == "127.0.0.1" and parsed.username == "agent"
    ), "INCOMPLETE: use isolated synthetic PostgreSQL"
    root = Path(os.environ.get("GW_MEDIA4_AI_SOURCE", ""))
    assert (
        root.is_dir() and (root / ".git").is_dir()
    ), "INCOMPLETE: frozen AI checkout required"
    assert (
        subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip()
        == AI_SHA
    )
    assert (
        subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True)
        == ""
    )
    assert (
        root / "node_modules" / "tsx"
    ).exists(), "INCOMPLETE: frozen transport dependencies required"
    work = tmp_path_factory.mktemp("gw-sb-media4-synthetic")
    schema = "gw_media4_" + uuid.uuid4().hex
    admin = create_engine(db_url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(db_url, connect_args={"options": f"-csearch_path={schema}"})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as db:
        consumer = Consumer(
            name=schema,
            type="agent",
            owner_name="synthetic test",
            owner_email="gw-media4@example.invalid",
            permissions=[],
        )
        db.add(consumer)
        db.commit()
        consumer_id = consumer.consumer_id
    principal = schema
    previous = {
        key: os.environ.get(key)
        for key in (
            "PARENT_MEDIA_ADAPTER_SECRET",
            "CHAT_BRIDGE_SECRET",
            "PARENT_MEDIA_PRINCIPAL",
            "PARENT_MEDIA_TICKET_CONSUMER_ID",
            "PARENT_MEDIA_TICKET_BOT_ID",
        )
    }
    os.environ.update(
        PARENT_MEDIA_ADAPTER_SECRET="synthetic-media4-only",
        CHAT_BRIDGE_SECRET="synthetic-media4-only",
        PARENT_MEDIA_PRINCIPAL=principal,
        PARENT_MEDIA_TICKET_CONSUMER_ID=consumer_id,
        PARENT_MEDIA_TICKET_BOT_ID="synthetic-media4",
    )
    app = FastAPI()
    app.include_router(chat_router)
    app.include_router(media_router, prefix="/api/v1")

    def database():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = database
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=port, log_level="error", lifespan="off"
        )
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started, "INCOMPLETE: real Gateway socket failed to start"
    enabled = threading.Event()
    stop = threading.Event()
    errors = []
    handled = []

    def responder():
        try:
            while not stop.is_set():
                if enabled.wait(0.01):
                    with factory() as db:
                        tasks = (
                            db.query(ParentMediaTask)
                            .filter_by(principal=principal, status="queued")
                            .all()
                        )
                        for task in tasks:
                            payload = copy.deepcopy(task.request_payload)
                            task_id = task.task_id
                            if not store.claim_task(db, task_id):
                                continue
                            metadata = {
                                "model": payload["model"],
                                "responseId": f"synthetic-media4:{task_id}",
                            }
                            if task.capability == "parent.storybook":
                                assets = work / task_id
                                assets.mkdir()
                                spec = payload["target"]["input"]["spec"]
                                for page in range(1, spec["pageCount"] + 1):
                                    Image.new(
                                        "RGB",
                                        (spec["width"], spec["height"]),
                                        (page * 20, 80, 120),
                                    ).save(assets / f"page_{page}.png")
                                output, _ = build_result(str(assets), payload)
                            elif task.capability == "chat.completion":
                                output = {
                                    "content": json.dumps(
                                        fixture("parent.answer.output"),
                                        ensure_ascii=False,
                                    )
                                }
                            elif payload["stage"] == "planning":
                                output = {
                                    "content": json.dumps(
                                        fixture("parent.storybook.plan"),
                                        ensure_ascii=False,
                                    )
                                }
                            else:
                                wire = payload["wire"]
                                review = {
                                    "stage": wire["stage"],
                                    "kind": wire["capability"],
                                    "targetDigest": wire["targetDigest"],
                                    "verdict": "pass",
                                    "checks": [
                                        {
                                            "criterion": "deterministic_protocol_fixture",
                                            "verdict": "pass",
                                            "evidence": [
                                                {
                                                    "pointer": "/input",
                                                    "reason": "synthetic test only",
                                                }
                                            ],
                                        }
                                    ],
                                    "revisionInstructions": [],
                                }
                                output = {
                                    "content": json.dumps(review, ensure_ascii=False)
                                }
                            assert store.mark_succeeded(db, task_id, output, metadata)
                            handled.append(task_id)
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=responder, daemon=True)
    worker.start()

    class Live:
        url = f"http://127.0.0.1:{port}"
        auth = {"Authorization": "Bearer synthetic-media4-only"}
        session = factory
        responder_enabled = enabled
        ai_root = root
        scratch = work
        responder_errors = errors

        def counts(self):
            with factory() as db:
                return (
                    db.query(ParentMediaTask).count(),
                    db.query(ReceivedMessage).count(),
                )

        def exchange(self, body):
            request_path = work / (uuid.uuid4().hex + ".json")
            request_path.write_text(json.dumps(body, ensure_ascii=False))
            runner = work / "frozen-transport.mjs"
            runner.write_text(
                '''import {readFileSync} from "node:fs";
import {ParentMediaTransports} from "'''
                + (root / "apps/api/src/parent-media-config.ts").as_uri()
                + """";
const request=JSON.parse(readFileSync(process.argv[2],"utf8"));
const base=process.argv[3];
const registry=[{ref:"synthetic.media4@1",model:request.model,
 url:base+(request.stage==="render"?"/api/v1/parent-media":"/api/v1/chat-bridge/sync"),
 secretEnv:"GW_MEDIA4_TEST_SECRET",secretVersion:"synthetic.v1",provenance:"synthetic_fixture",
 environments:["development"],verificationRef:"synthetic.media4.contract@1",timeoutMs:10000,
 maxResponseBytes:16777216,deadlineSeconds:60,pollIntervalSeconds:1}];
const transport=new ParentMediaTransports(registry,{GW_MEDIA4_TEST_SECRET:"synthetic-media4-only"});
const pin=transport.pin("synthetic.media4@1","development"),signal=AbortSignal.timeout(15000);
const accepted=await transport.prepareStageSubmit(pin,request,signal)();
let state;
while(true){state=await transport.prepareStagePoll(pin,accepted.task_id,signal,request)();
 if(state.status==="succeeded"||state.status==="failed")break;
 await new Promise(resolve=>setTimeout(resolve,10));}
console.log(JSON.stringify({accepted,state}));
"""
            )
            result = subprocess.run(
                [
                    "node",
                    "--import",
                    str(root / "node_modules/tsx/dist/loader.mjs"),
                    str(runner),
                    str(request_path),
                    self.url,
                ],
                capture_output=True,
                text=True,
                timeout=25,
            )
            assert result.returncode == 0, result.stderr
            assert not errors, errors
            return json.loads(result.stdout)

    live = Live()
    print(
        f"Synthetic isolation identity: schema={schema}; consumer={consumer_id}; socket=127.0.0.1:{port}; frozen AI={AI_SHA}"
    )
    try:
        yield live
    finally:
        stop.set()
        enabled.set()
        worker.join(5)
        server.should_exit = True
        thread.join(5)
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    assert not errors, errors


def bind(body):
    body["requestId"] = str(uuid.uuid4())
    body["idempotency_key"] = f"synthetic-media4:{uuid.uuid4().hex}"
    body["targetDigest"] = digest_of(body["target"])
    return body


def test_five_stages_frozen_ai_http_transport(live_gateway):
    live = live_gateway
    live.responder_enabled.set()
    rendered = None
    for stage in ("input_review", "planning", "plan_review", "render", "post_review"):
        body = request_v4(stage=stage)
        if stage == "post_review":
            body["target"]["render"] = rendered
            body["target"]["probeEvidence"] = []
            for asset in rendered["assets"]:
                raw = base64.b64decode(asset["dataBase64"], validate=True)
                with Image.open(io.BytesIO(raw)) as image:
                    image.load()
                    assert image.size == (64, 64)
                body["target"]["probeEvidence"].append(
                    {
                        "slot": asset["slot"],
                        "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                        "byteLength": len(raw),
                        "width": 64,
                        "height": 64,
                        "codec": "png",
                    }
                )
        result = live.exchange(bind(body))
        state = result["state"]
        assert state["status"] == "succeeded"
        assert state["responseMetadata"]["model"] == body["model"]
        assert state["responseMetadata"]["responseId"].startswith("synthetic-media4:")
        if stage == "render":
            rendered = state["result"]
            assert len(rendered["assets"]) == 6
            assert rendered["captions"] == []
        else:
            view = httpx.get(
                trust_env=False,
                url=live.url + "/api/v1/chat-bridge/tasks/" + state["task_id"],
                headers=live.auth,
            ).json()
            envelope = view["result"]
            assert (
                envelope["requestId"] == body["requestId"]
                and envelope["targetDigest"] == body["targetDigest"]
            )
            assert (
                envelope["provenance"] == "synthetic_fixture"
                and envelope["responseMetadata"] == state["responseMetadata"]
            )
            assert envelope["output"] == state["result"]
            if stage == "planning":
                assert state["result"] == fixture("parent.storybook.plan")
            else:
                assert (
                    state["result"]["stage"] == stage
                    and state["result"]["targetDigest"] == body["targetDigest"]
                )


def test_complete_natural_answer_chat_http_roundtrip(live_gateway):
    live = live_gateway
    live.responder_enabled.set()
    body = {
        "model": "gemini-pro",
        "messages": [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "questionCore": "为什么会下雨？",
                        "ageRange": {"minYears": 3, "maxYears": 6},
                    },
                    ensure_ascii=False,
                ),
            }
        ],
    }
    response = httpx.post(
        trust_env=False,
        url=live.url + "/v1/chat/completions",
        json=body,
        headers=dict(
            live.auth,
            **{
                "X-Async": "true",
                "X-Idempotency-Key": f"natural-media4:{uuid.uuid4().hex}",
            },
        ),
    )
    assert response.status_code == 202
    task_id = response.json()["task_id"]
    for _ in range(100):
        view = httpx.get(
            trust_env=False,
            url=live.url + "/api/v1/chat-bridge/tasks/" + task_id,
            headers=live.auth,
        ).json()
        if view["status"] == "succeeded":
            break
        time.sleep(0.01)
    assert view["status"] == "succeeded"
    assert json.loads(view["content"]) == fixture("parent.answer.output")
    assert json.loads(view["result"]["choices"][0]["message"]["content"]) == fixture(
        "parent.answer.output"
    )
    with live.session() as db:
        task = db.query(ParentMediaTask).filter_by(task_id=task_id).one()
        assert task.request_payload["wire"]["request"] == body


def test_real_model_auth_guards_do_not_create_tasks(live_gateway):
    live = live_gateway
    before = live.counts()
    bad = request_v4("parent.video")
    bad["policyVersion"] = "smartbaby.parent-media@6"
    response = httpx.post(
        trust_env=False,
        url=live.url + "/api/v1/parent-media/tasks",
        json=bind(bad),
        headers=live.auth,
    )
    assert response.status_code == 422, response.text
    response = httpx.post(
        trust_env=False,
        url=live.url + "/api/v1/parent-media/tasks",
        json=bind(request_v4()),
        headers={"Authorization": "Bearer wrong-synthetic"},
    )
    assert response.status_code == 401
    secret = os.environ.pop("PARENT_MEDIA_ADAPTER_SECRET")
    try:
        assert (
            httpx.post(
                trust_env=False,
                url=live.url + "/api/v1/parent-media/tasks",
                json=bind(request_v4()),
                headers=live.auth,
            ).status_code
            == 503
        )
    finally:
        os.environ["PARENT_MEDIA_ADAPTER_SECRET"] = secret
    assert live.counts() == before


def test_replay_lost_ack_claim_terminal_get_and_cross_version(live_gateway):
    live = live_gateway
    live.responder_enabled.clear()
    body = bind(request_v4(stage="planning"))
    before = live.counts()
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        # Discard original ACK to simulate loss after durable acceptance.
        assert (
            client.post(
                "/api/v1/chat-bridge/sync", json=body, headers={"X-Async": "true"}
            ).status_code
            == 202
        )
        replay = client.post(
            "/api/v1/chat-bridge/sync", json=body, headers={"X-Async": "true"}
        )
        task_id = replay.json()["task_id"]
        assert live.counts() == (before[0] + 1, before[1] + 1)
        changed = copy.deepcopy(body)
        changed["revision"] = 1
        assert client.post("/api/v1/chat-bridge/sync", json=changed).status_code == 409
        changed = copy.deepcopy(body)
        changed["policyVersion"] = "smartbaby.parent-media@3"
        assert client.post("/api/v1/chat-bridge/sync", json=changed).status_code == 409

        def claim(_):
            with live.session() as db:
                return store.claim_task(db, task_id)

        with ThreadPoolExecutor(max_workers=8) as pool:
            assert sum(pool.map(claim, range(8))) == 1
        with live.session() as db:
            meta = {"model": body["model"], "responseId": "synthetic-media4:manual"}
            assert store.mark_succeeded(
                db,
                task_id,
                {"content": json.dumps(fixture("parent.storybook.plan"))},
                meta,
            )
            assert not store.mark_failed(
                db, task_id, "LATE_RESULT", "synthetic late result"
            )
            assert not store.mark_succeeded(db, task_id, {"content": "overwrite"}, meta)
        first = client.get("/api/v1/chat-bridge/tasks/" + task_id).json()
        assert first["status"] == "succeeded"
        assert client.get("/api/v1/chat-bridge/tasks/" + task_id).json() == first
        assert (
            client.post(
                "/api/v1/chat-bridge/sync", json=body, headers={"X-Async": "true"}
            ).json()["task_id"]
            == task_id
        )
        assert live.counts() == (before[0] + 1, before[1] + 1)
        principal = os.environ["PARENT_MEDIA_PRINCIPAL"]
        os.environ["PARENT_MEDIA_PRINCIPAL"] = "synthetic-wrong-principal"
        try:
            assert client.get("/api/v1/chat-bridge/tasks/" + task_id).status_code == 404
        finally:
            os.environ["PARENT_MEDIA_PRINCIPAL"] = principal


def test_http_strict_version_boundary_and_v3_render_preserved(live_gateway):
    live = live_gateway
    live.responder_enabled.clear()
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        before = live.counts()
        for change in (
            "missing",
            "unknown",
            "mixed_v4",
            "mixed_v3",
            "mixed_v3_scene",
            "digest",
        ):
            body = bind(
                request_v4("parent.video")
                if change in ("mixed_v4", "mixed_v3_scene")
                else request_v4()
            )
            if change == "missing":
                del body["policyVersion"]
            elif change == "unknown":
                body["policyVersion"] = "smartbaby.parent-media@999"
            elif change == "mixed_v4":
                body["target"]["plan"]["scenes"][0]["section"] = "directExplanation"
                body["targetDigest"] = digest_of(body["target"])
            elif change == "mixed_v3_scene":
                body["policyVersion"] = "smartbaby.parent-media@3"
            elif change == "mixed_v3":
                body["policyVersion"] = "smartbaby.parent-media@3"
                body["target"]["input"]["answer"][
                    "parentGuidance"
                ] = "unknown media field"
                body["targetDigest"] = digest_of(body["target"])
            else:
                body["targetDigest"] = "sha256:" + "0" * 64
            response = client.post("/api/v1/parent-media/tasks", json=body)
            assert response.status_code == (
                400 if change == "digest" else 422
            ), response.text
            assert live.counts() == before
        for version in ("smartbaby.parent-media@3", "smartbaby.parent-media@4"):
            body = bind(request_v4())
            body["policyVersion"] = version
            response = client.post("/api/v1/parent-media/tasks", json=body)
            assert response.status_code == 202, response.text
            assert set(response.json()) == {"task_id", "status"}
            assert response.json()["status"] == "queued"
            task_id = response.json()["task_id"]
            assert (
                client.post("/api/v1/parent-media/tasks", json=body).json()["task_id"]
                == task_id
            )
            view = client.get("/api/v1/parent-media/tasks/" + task_id)
            assert view.status_code == 200 and view.json()["status"] == "queued"
        assert live.counts() == (before[0] + 2, before[1] + 2)
    live.responder_enabled.set()


def test_real_http_504_recovers_original_v4_task(live_gateway, monkeypatch):
    from dataclasses import replace

    from src.services.chat_bridge_service import ChatBridgeConfig

    live = live_gateway
    live.responder_enabled.clear()
    original = ChatBridgeConfig.from_env
    # Test-only time compression of configuration; real handler/service polling
    # and durable SQL are unchanged. No model or HTTP response is mocked.
    monkeypatch.setattr(
        ChatBridgeConfig,
        "from_env",
        lambda: replace(original(), timeout_seconds=0.03, poll_interval_seconds=0.005),
    )
    body = bind(request_v4(stage="planning"))
    before = live.counts()
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        response = client.post("/api/v1/chat-bridge/sync", json=body)
        assert response.status_code == 504, response.text
        task_id = response.headers["X-Task-ID"]
        assert response.headers["Location"] == response.headers["X-Poll-URL"]
        replay = client.post(
            "/api/v1/chat-bridge/sync", json=body, headers={"X-Async": "true"}
        )
        assert replay.status_code == 202 and replay.json()["task_id"] == task_id
        assert live.counts() == (before[0] + 1, before[1] + 1)
        live.responder_enabled.set()
        for _ in range(100):
            view = client.get(response.headers["Location"]).json()
            if view["status"] == "succeeded":
                break
            time.sleep(0.01)
        assert view["status"] == "succeeded"
        assert view["output"] == fixture("parent.storybook.plan")
        assert live.counts() == (before[0] + 1, before[1] + 1)


@pytest.mark.parametrize("value", [True, False, 1.0, "1", None])
def test_v4_integer_schema_http_rejection_writes_nothing(live_gateway, value):
    live = live_gateway
    before = live.counts()
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        for stage, route in (
            ("render", "/api/v1/parent-media/tasks"),
            ("planning", "/api/v1/chat-bridge/sync"),
        ):
            body = bind(request_v4(stage=stage))
            body["schemaVersion"] = value
            original = copy.deepcopy(body)
            response = client.post(route, json=body, headers={"X-Async": "true"})
            assert response.status_code == 422 and "schemaVersion" in response.text
            assert body == original
            assert live.counts() == before


@pytest.mark.parametrize(
    "capability,other", [("parent.storybook", "scenes"), ("parent.video", "pages")]
)
def test_v4_null_mixed_plan_http_rejection_writes_nothing(
    live_gateway, capability, other
):
    live = live_gateway
    before = live.counts()
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        for stage, route in (
            ("render", "/api/v1/parent-media/tasks"),
            ("plan_review", "/api/v1/chat-bridge/sync"),
        ):
            body = request_v4(capability, stage=stage)
            body["target"]["plan"][other] = None
            bind(body)
            response = client.post(route, json=body, headers={"X-Async": "true"})
            assert response.status_code == 422 and "plan" in response.text
            assert live.counts() == before


def test_v4_invalid_planning_output_is_rejected_without_silent_repair(live_gateway):
    live = live_gateway
    live.responder_enabled.clear()
    body = bind(request_v4(stage="planning"))
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        response = client.post(
            "/api/v1/chat-bridge/sync", json=body, headers={"X-Async": "true"}
        )
        assert response.status_code == 202
        task_id = response.json()["task_id"]
        plan = fixture("parent.storybook.plan")
        plan["scenes"] = None
        encoded = json.dumps(plan, ensure_ascii=False)
        with live.session() as db:
            assert store.claim_task(db, task_id)
            assert store.mark_succeeded(
                db,
                task_id,
                {"content": encoded},
                {"model": body["model"], "responseId": "synthetic-media4:invalid-plan"},
            )
        view = client.get("/api/v1/chat-bridge/tasks/" + task_id).json()
        assert view["status"] == "failed"
        assert view["error"]["code"] == "OUTPUT_VALIDATION_FAILED"
        assert view["result"]["output"] is None
        with live.session() as db:
            task = db.query(ParentMediaTask).filter_by(task_id=task_id).one()
            assert task.result_payload["content"] == encoded
    live.responder_enabled.set()


def test_v4_nonblank_differential_against_frozen_ai_runtime(live_gateway):
    from pydantic import ValidationError

    from src.services.parent_media_contracts import ParentAnswerOutputV4
    from tests.test_parent_media_v4_conformance import one_scene, validate_render

    live = live_gateway
    cases = []
    values = [
        "\ufeff",
        "\u0085",
        "\u001c",
        "\u001d",
        "\u001e",
        "\u001f",
        "\u00a0",
        "\u2028",
        "\ufeff文字\u0085",
    ]
    for value in values:
        body = one_scene()
        scene = body["target"]["plan"]["scenes"][0]
        scene["narrationSegments"][0]["text"] = value
        scene["captions"][0]["text"] = value
        cases.append({"kind": "video", "body": body})
        for path in (
            ("input", "questionCore"),
            ("input", "answer", "body"),
            ("input", "answer", "factBasis", "coreFacts", 0),
            ("input", "answer", "factBasis", "boundaries", 0),
            ("plan", "title"),
            ("plan", "learningGoal"),
            ("plan", "visualStyle"),
            ("plan", "continuityNotes"),
            ("plan", "characters", 0, "description"),
            ("plan", "coReading", "closing"),
            ("plan", "coReading", "prompt"),
            ("plan", "coReading", "adultGuidance"),
            ("plan", "coReading", "conditions"),
            ("plan", "pages", 0, "text"),
            ("plan", "pages", 0, "visualPrompt"),
        ):
            story = request_v4()
            parent = story["target"]
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = value
            cases.append({"kind": "storybook", "body": story})
        answer = fixture("parent.answer.output")
        answer["parentGuidance"] = value
        cases.append({"kind": "answer", "answer": answer})
    vector_path = live.scratch / "ecmascript-nonblank-cases.json"
    vector_path.write_text(json.dumps(cases, ensure_ascii=False))
    runner = live.scratch / "ecmascript-nonblank-differential.mjs"
    runner.write_text(
        '''import {readFileSync} from "node:fs";
import {validateParentVideoInput,validateParentVideoPlan,validateParentStorybookInput,validateParentStorybookPlan} from "'''
        + (live.ai_root / "packages/contracts/src/parent-media.ts").as_uri()
        + '''";
import {validateContract} from "'''
        + (live.ai_root / "packages/contracts/src/index.ts").as_uri()
        + """";
const cases=JSON.parse(readFileSync(process.argv[2],"utf8"));
console.log(JSON.stringify(cases.map(c=>c.kind==="answer"?validateContract("ParentAnswerOutput",c.answer).valid:
 c.kind==="video"?validateParentVideoInput(c.body.target.input).valid&&validateParentVideoPlan(c.body.target.plan,c.body.target.input).valid:
 validateParentStorybookInput(c.body.target.input).valid&&validateParentStorybookPlan(c.body.target.plan,c.body.target.input).valid)));
"""
    )
    result = subprocess.run(
        [
            "node",
            "--import",
            str(live.ai_root / "node_modules/tsx/dist/loader.mjs"),
            str(runner),
            str(vector_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    authority = json.loads(result.stdout)
    observed = []
    for case in cases:
        try:
            if case["kind"] == "answer":
                output = ParentAnswerOutputV4.model_validate(
                    case["answer"]
                ).model_dump()
                assert output == case["answer"]
            else:
                output = validate_render(case["body"]).model_dump(
                    mode="json", exclude_none=True
                )
                assert output == case["body"]
            observed.append(True)
        except ValidationError:
            observed.append(False)
    assert observed == authority
    assert len(cases) == 153
    print(
        "Frozen AI ECMAScript nonblank differential: 153 exact decisions, no text normalization"
    )


def test_v4_nonblank_http_rejects_bom_and_preserves_ecmascript_nonwhitespace(
    live_gateway,
):
    live = live_gateway
    live.responder_enabled.clear()
    with httpx.Client(base_url=live.url, headers=live.auth, trust_env=False) as client:
        for value in ("\ufeff", "\u0085", "\u001c", "\u001d", "\u001e", "\u001f"):
            body = request_v4(stage="plan_review")
            body["target"]["plan"]["pages"][0]["text"] = value
            bind(body)
            before = live.counts()
            response = client.post(
                "/api/v1/chat-bridge/sync", json=body, headers={"X-Async": "true"}
            )
            if value == "\ufeff":
                assert response.status_code == 422
                assert live.counts() == before
            else:
                assert response.status_code == 202, response.text
                assert live.counts() == (before[0] + 1, before[1] + 1)
                with live.session() as db:
                    task = (
                        db.query(ParentMediaTask)
                        .filter_by(task_id=response.json()["task_id"])
                        .one()
                    )
                    assert task.request_payload["wire"] == body
                    assert (
                        task.request_payload["target"]["plan"]["pages"][0]["text"]
                        == value
                    )
    live.responder_enabled.set()


def test_v4_ecmascript_model_metadata_roundtrips_original_nonblank(live_gateway):
    live = live_gateway
    live.responder_enabled.set()
    body = bind(request_v4(stage="planning"))
    body["model"] = "\u0085"
    result = live.exchange(body)
    assert result["state"]["status"] == "succeeded"
    assert result["state"]["responseMetadata"]["model"] == "\u0085"
