"""
chat 桥接单测与集成测试：
- 信封形状、/sync 校验、阶段输出解析、chat 回执守卫、reply 内容装载。
- 异步 opt-in (Header / body / tasks 接口)、幂等防重与 409 冲突控制、任务只读视图观察。
"""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from agent.media_worker import store as store_mod
from agent.media_worker.media_cli import load_reply_content
from src.api.v1.chat_bridge import router as chat_bridge_router
from src.core.database import get_db
from src.models.consumer import Consumer
from src.models.parent_media_task import ParentMediaTask
from src.services.chat_bridge_service import (
    CHAT_CAPABILITY_COMPLETION,
    ChatBridgeValidationError,
    build_chat_workorder_content,
    build_sync_specs,
    messages_brief,
    parse_stage_output,
    validate_sync_request,
)
from src.services.parent_media_contracts import digest_of
from src.services.parent_media_service import ParentMediaConfig


def _valid_target(with_plan: bool = False, page_count: int = 3) -> dict:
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
                "pageCount": page_count,
                "width": 64,
                "height": 64,
                "mimeType": "image/png",
            },
        }
    }
    if with_plan:
        target["plan"] = {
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
                for i in range(1, page_count + 1)
            ],
        }
    return target


def _sync_body(stage: str = "planning", provenance: str = "real") -> dict:
    target = _valid_target(with_plan=(stage in ("plan_review", "post_review")))
    if stage == "post_review":
        target["render"] = {
            "assets": [
                {"slot": "page:1", "mimeType": "image/png", "dataBase64": "aW1hZ2Ux"},
                {"slot": "page:2", "mimeType": "image/png", "dataBase64": "aW1hZ2Uy"},
                {"slot": "page:3", "mimeType": "image/png", "dataBase64": "aW1hZ2Uz"},
            ],
            "captions": [],
        }
        target["probeEvidence"] = [
            {
                "slot": f"page:{i}",
                "sha256": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
                "byteLength": 1024,
                "width": 64,
                "height": 64,
                "codec": "png",
            }
            for i in range(1, 4)
        ]
    return {
        "schemaVersion": 1,
        "requestId": "11111111-2222-4333-8444-555555555555",
        "idempotency_key": "sync-test-1",
        "capability": "parent.storybook",
        "stage": stage,
        "revision": 0,
        "model": "gemini-pro",
        "policyVersion": "smartbaby.parent-media@3",
        "promptVersion": "smartbaby.parent-media.narrative-plan@1",
        "instructions": "plan the storybook",
        "targetDigest": digest_of(target),
        "target": target,
        "revisionInstructions": [],
        "provenance": provenance,
        "limits": {
            "maxAssetBytes": 1048576,
            "maxTotalAssetBytes": 8388608,
            "maxTextLength": 2000,
        },
    }


class TestWorkorderEnvelope:
    def test_envelope_carries_specs_verbatim(self):
        specs = {"messages": [{"role": "user", "content": "你好"}]}
        envelope = build_chat_workorder_content(
            "pmt_x", CHAT_CAPABILITY_COMPLETION, "gemini", "你好", specs
        )
        assert envelope["biz"] == "chat.workorder.v1"
        assert envelope["ref"] == "pmt_x"
        assert envelope["work"] == "chat.completion"
        assert envelope["specs"] is specs

    def test_messages_brief_prefers_last_user_message(self):
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "第一个问题"},
            {"role": "user", "content": "第二个问题"},
        ]
        assert messages_brief(messages) == "第二个问题"

    def test_messages_brief_falls_back_to_empty(self):
        assert messages_brief([{"role": "system", "content": "s"}]) == ""


class TestSyncValidation:
    def test_valid_planning_passes(self):
        assert validate_sync_request(_sync_body()) == "planning"

    def test_real_and_fixture_provenance_both_accepted(self):
        assert validate_sync_request(_sync_body(provenance="real")) == "planning"
        assert (
            validate_sync_request(_sync_body(provenance="synthetic_fixture"))
            == "planning"
        )

    def test_unknown_provenance_rejected(self):
        body = _sync_body()
        body["provenance"] = "mock"
        with pytest.raises(ChatBridgeValidationError, match="provenance"):
            validate_sync_request(body)

    def test_digest_mismatch_rejected(self):
        body = _sync_body()
        body["targetDigest"] = "bad" + body["targetDigest"][3:]
        with pytest.raises(ChatBridgeValidationError, match="targetDigest"):
            validate_sync_request(body)

    def test_policy_version_mismatch_rejected(self):
        body = _sync_body()
        body["policyVersion"] = "smartbaby.parent-media@1"
        with pytest.raises(ChatBridgeValidationError, match="policyVersion"):
            validate_sync_request(body)

    def test_plan_review_requires_target_plan(self):
        body = _sync_body(stage="plan_review")
        del body["target"]["plan"]
        body["targetDigest"] = digest_of(body["target"])
        with pytest.raises(ChatBridgeValidationError, match="target"):
            validate_sync_request(body)

    def test_post_review_requires_target_plan(self):
        body = _sync_body(stage="post_review")
        del body["target"]["plan"]
        body["targetDigest"] = digest_of(body["target"])
        with pytest.raises(ChatBridgeValidationError, match="target"):
            validate_sync_request(body)

    def test_video_with_storybook_spec_rejected(self):
        body = _sync_body()
        body["capability"] = "parent.video"
        with pytest.raises(ChatBridgeValidationError):
            validate_sync_request(body)

    def test_sync_specs_carry_instructions_verbatim(self):
        body = _sync_body()
        specs = build_sync_specs(body, "planning")
        assert specs["instructions"] == "plan the storybook"
        assert specs["policyVersion"] == "smartbaby.parent-media@3"
        assert specs["outputContract"]
        assert "plan" not in specs

    def test_plan_review_specs_include_plan(self):
        body = _sync_body(stage="plan_review")
        specs = build_sync_specs(body, "plan_review")
        assert specs["plan"]["title"] == "天上为什么会有冰"


class TestStageOutputParsing:
    def _valid_plan_dict(self, page_count: int = 3):
        return {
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
                for i in range(1, page_count + 1)
            ],
        }

    def test_planning_json_accepted(self):
        output = self._valid_plan_dict(3)
        target = _valid_target(page_count=3)
        parsed, error = parse_stage_output(
            "planning", json.dumps(output), target=target
        )
        assert error is None
        assert parsed == output

    def test_planning_with_code_fence_stripped(self):
        output = self._valid_plan_dict(3)
        target = _valid_target(page_count=3)
        fenced = f"```json\n{json.dumps(output)}\n```"
        parsed, error = parse_stage_output("planning", fenced, target=target)
        assert error is None
        assert parsed["title"] == "天上为什么会有冰"

    def test_planning_extra_field_rejected(self):
        output = self._valid_plan_dict(3)
        output["pages"][0]["extraField"] = "unexpected"
        target = _valid_target(page_count=3)
        parsed, error = parse_stage_output(
            "planning", json.dumps(output), target=target
        )
        assert parsed is None
        assert "extra_forbidden" in error or "extraField" in error

    def test_planning_missing_pages_rejected(self):
        target = _valid_target(page_count=3)
        parsed, error = parse_stage_output("planning", '{"title": "t"}', target=target)
        assert parsed is None
        assert error

    def test_planning_page_count_mismatch_rejected(self):
        output = self._valid_plan_dict(2)
        target = _valid_target(page_count=3)
        parsed, error = parse_stage_output(
            "planning", json.dumps(output), target=target
        )
        assert parsed is None
        assert "spec.pageCount" in error

    def test_review_shape_accepted(self):
        content = (
            '{"stage":"input_review","kind":"parent.storybook","targetDigest":"d",'
            '"verdict":"pass","checks":[{"criterion":"safe","verdict":"pass",'
            '"evidence":[{"pointer":"/question","reason":"ok"}]}],'
            '"revisionInstructions":[]}'
        )
        parsed, error = parse_stage_output("input_review", content)
        assert error is None
        assert parsed["verdict"] == "pass"

    def test_review_severity_rule_enforced(self):
        content = (
            '{"stage":"input_review","kind":"parent.storybook","targetDigest":"d",'
            '"verdict":"pass","checks":[{"criterion":"safe","verdict":"revise",'
            '"evidence":[{"pointer":"/question","reason":"needs fix"}]}],'
            '"revisionInstructions":[]}'
        )
        parsed, error = parse_stage_output("input_review", content)
        assert parsed is None
        assert "aggregate verdict" in error

    def test_non_json_rejected(self):
        parsed, error = parse_stage_output("planning", "这不是 JSON")
        assert parsed is None
        assert "JSON" in error


class TestChatReceipt:
    def _payload(self, **overrides):
        payload = {
            "schemaVersion": 1,
            "capability": "chat.completion",
            "model": "gemini",
            "provenance": "real",
            "limits": {
                "maxAssetBytes": 1048576,
                "maxTotalAssetBytes": 8388608,
                "maxTextLength": 2000,
            },
        }
        payload.update(overrides)
        return payload

    def test_real_provenance_chat_metadata(self):
        receipt = store_mod.build_chat_receipt(self._payload(), "pmt_1")
        assert receipt == {
            "model": "gemini",
            "responseId": "gemini:pmt_1",
        }

    def test_missing_model_rejected(self):
        payload = self._payload(model="")
        with pytest.raises(ValueError, match="model"):
            store_mod.build_chat_receipt(payload, "pmt_1")

    def test_non_chat_capability_rejected(self):
        payload = self._payload(capability="parent.storybook")
        with pytest.raises(ValueError, match="chat"):
            store_mod.build_chat_receipt(payload, "pmt_1")

    def test_media_receipt_still_rejects_real_provenance(self):
        payload = self._payload(capability="parent.storybook")
        with pytest.raises(ValueError, match="synthetic_fixture"):
            store_mod.build_receipt(payload, "pmt_1")


class TestReplyContent:
    def test_valid_text_roundtrip(self, tmp_path):
        path = tmp_path / "out.txt"
        path.write_text("答案 JSON 或纯文本", encoding="utf-8")
        assert load_reply_content(str(path)) == "答案 JSON 或纯文本"

    def test_empty_file_rejected(self, tmp_path):
        path = tmp_path / "empty.txt"
        path.write_text("", encoding="utf-8")
        with pytest.raises(ValueError):
            load_reply_content(str(path))

    def test_oversize_rejected(self, tmp_path):
        path = tmp_path / "big.txt"
        path.write_bytes(b"x" * 65537)
        with pytest.raises(ValueError):
            load_reply_content(str(path))

    def test_control_char_rejected(self, tmp_path):
        path = tmp_path / "bad.txt"
        path.write_text("a\x00b", encoding="utf-8")
        with pytest.raises(ValueError):
            load_reply_content(str(path))


# --- API 集成测试 ---


@pytest.fixture
def chat_db(db_engine):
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
def chat_consumer(chat_db):
    consumer = Consumer(
        name="svc-chat-test",
        type="agent",
        owner_name="ops",
        owner_email="ops@example.com",
        permissions=[],
    )
    chat_db.add(consumer)
    chat_db.flush()
    return consumer


@pytest.fixture
def chat_config(chat_consumer, monkeypatch):
    monkeypatch.setenv("PARENT_MEDIA_PRINCIPAL", "aiservice-test")
    monkeypatch.setenv("PARENT_MEDIA_TICKET_CONSUMER_ID", chat_consumer.consumer_id)
    monkeypatch.setenv("PARENT_MEDIA_TICKET_BOT_ID", "ops")
    return ParentMediaConfig.from_env()


def make_chat_client(db) -> TestClient:
    app = FastAPI()
    app.include_router(chat_bridge_router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


AUTH_HEADER = {"Authorization": "Bearer chat-test-secret"}


@pytest.mark.integration
class TestChatBridgeApi:
    def test_unconfigured_secret_is_503(self, chat_db, monkeypatch):
        monkeypatch.delenv("PARENT_MEDIA_ADAPTER_SECRET", raising=False)
        client = make_chat_client(chat_db)
        payload = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "hi"}],
        }
        resp = client.post("/v1/chat/completions", json=payload, headers=AUTH_HEADER)
        assert resp.status_code == 503

    def test_wrong_secret_is_401(self, chat_db, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        payload = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "hi"}],
        }
        resp = client.post(
            "/v1/chat/completions",
            json=payload,
            headers={"Authorization": "Bearer wrong-secret"},
        )
        assert resp.status_code == 401

    def test_v1_chat_completions_async_header_returns_202(
        self, chat_db, chat_config, monkeypatch
    ):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        payload = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "你好，请讲个故事"}],
        }
        headers = {
            **AUTH_HEADER,
            "X-Async": "true",
            "X-Idempotency-Key": "test-idem-01",
        }
        resp = client.post("/v1/chat/completions", json=payload, headers=headers)
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "queued"
        assert body["task_id"].startswith("pmt_")
        assert body["poll_url"] == f"/api/v1/chat-bridge/tasks/{body['task_id']}"
        assert resp.headers.get("Location") == body["poll_url"]

    def test_v1_chat_completions_async_body_returns_202(
        self, chat_db, chat_config, monkeypatch
    ):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        payload = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "你好"}],
            "async": True,
        }
        resp = client.post("/v1/chat/completions", json=payload, headers=AUTH_HEADER)
        assert resp.status_code == 202
        assert resp.json()["status"] == "queued"

    def test_sync_stage_async_returns_202(self, chat_db, chat_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        body = _sync_body(stage="planning")
        headers = {**AUTH_HEADER, "Prefer": "respond-async"}
        resp = client.post("/api/v1/chat-bridge/sync", json=body, headers=headers)
        assert resp.status_code == 202
        assert resp.json()["status"] == "queued"

    def test_unified_tasks_endpoint_returns_202(
        self, chat_db, chat_config, monkeypatch
    ):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        body = _sync_body(stage="planning")
        resp = client.post("/chat-bridge/tasks", json=body, headers=AUTH_HEADER)
        assert resp.status_code == 202
        assert resp.json()["status"] == "queued"

    def test_idempotent_replay_and_409_conflict(
        self, chat_db, chat_config, monkeypatch
    ):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        headers = {**AUTH_HEADER, "X-Async": "true", "X-Idempotency-Key": "same-key-01"}
        body1 = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "问题A"}],
        }
        resp1 = client.post("/v1/chat/completions", json=body1, headers=headers)
        assert resp1.status_code == 202
        task_id_1 = resp1.json()["task_id"]

        # 同 key 同 payload 重放 -> 返回原 task_id
        resp2 = client.post("/v1/chat/completions", json=body1, headers=headers)
        assert resp2.status_code == 202
        assert resp2.json()["task_id"] == task_id_1

        # 同 key 不同 payload -> 409 Conflict
        body2 = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "问题B"}],
        }
        resp3 = client.post("/v1/chat/completions", json=body2, headers=headers)
        assert resp3.status_code == 409

    def test_observe_task_view(self, chat_db, chat_config, monkeypatch):
        monkeypatch.setenv("PARENT_MEDIA_ADAPTER_SECRET", "chat-test-secret")
        client = make_chat_client(chat_db)
        headers = {**AUTH_HEADER, "X-Async": "true"}
        body = {
            "model": "gemini-pro",
            "messages": [{"role": "user", "content": "观察测试"}],
        }
        post_resp = client.post("/v1/chat/completions", json=body, headers=headers)
        task_id = post_resp.json()["task_id"]

        # 排队中只读视图
        get_resp = client.get(
            f"/api/v1/chat-bridge/tasks/{task_id}", headers=AUTH_HEADER
        )
        assert get_resp.status_code == 200
        assert get_resp.json()["status"] == "queued"
        assert get_resp.json()["task_id"] == task_id

        # 模拟执行成功
        task = chat_db.query(ParentMediaTask).filter_by(task_id=task_id).first()
        task.status = "succeeded"
        task.result_payload = {"content": "这是生成的回答"}
        task.receipt_payload = {
            "model": "gemini-pro",
            "responseId": f"gemini:{task_id}",
        }
        chat_db.flush()

        # 成功后查询完整结果
        get_resp_done = client.get(
            f"/api/v1/chat-bridge/tasks/{task_id}", headers=AUTH_HEADER
        )
        assert get_resp_done.status_code == 200
        done_body = get_resp_done.json()
        assert done_body["status"] == "succeeded"
        assert "receipt" not in done_body
        assert done_body["responseMetadata"] == {
            "model": "gemini-pro",
            "responseId": f"gemini:{task_id}",
        }
        assert done_body["content"] == "这是生成的回答"
        assert (
            done_body["result"]["choices"][0]["message"]["content"] == "这是生成的回答"
        )

        # 404 测试
        not_found = client.get(
            "/api/v1/chat-bridge/tasks/pmt_unknown", headers=AUTH_HEADER
        )
        assert not_found.status_code == 404
