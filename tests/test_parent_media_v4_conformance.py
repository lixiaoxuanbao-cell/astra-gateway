"""Frozen AI @4 vectors; @3 remains an independent strict protocol."""

import copy
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from src.services.chat_bridge_service import (
    ChatBridgeValidationError,
    parse_stage_output,
    validate_sync_request,
)
from src.services.parent_media_contracts import (
    ParentAnswerOutputV4,
    ParentMediaRenderRequest,
    ParentMediaRenderRequestByVersion,
    RenderOutput,
    RenderOutputV4,
    digest_of,
)
from tests.test_chat_bridge import _sync_body

FIXTURES = Path(__file__).parent / "fixtures" / "parent_media_v4"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def request_v4(capability="parent.storybook", stage="render"):
    target = {"input": fixture(f"{capability}.input")}
    if stage in ("render", "plan_review", "post_review"):
        target["plan"] = fixture(f"{capability}.plan")
    body = _sync_body()
    body.update(
        capability=capability,
        stage=stage,
        target=target,
        targetDigest=digest_of(target),
        policyVersion="smartbaby.parent-media@4",
        provenance="synthetic_fixture",
        model="gemini-image-test" if stage == "render" else "gemini-pro",
    )
    return body


def validate_render(body):
    return TypeAdapter(ParentMediaRenderRequestByVersion).validate_python(body)


@pytest.mark.unit
class TestV4FrozenVectors:
    def test_source_hashes(self):
        manifest = fixture("manifest")
        assert manifest["sourceCommit"] == "bbdf64b613eef9b488036e7c69f8957696997a25"
        for item in manifest["files"]:
            assert (
                hashlib.sha256((FIXTURES / item["file"]).read_bytes()).hexdigest()
                == item["sha256"]
            )

    @pytest.mark.parametrize("capability", ["parent.storybook", "parent.video"])
    def test_exact_ai_render(self, capability):
        body = request_v4(capability)
        assert validate_render(body).model_dump(mode="json", exclude_none=True) == body

    @pytest.mark.parametrize("stage", ["input_review", "planning", "plan_review"])
    def test_sync_v4_storybook(self, stage):
        assert validate_sync_request(request_v4(stage=stage)) == stage

    def test_natural_answer_full_roundtrip(self):
        answer = fixture("parent.answer.output")
        assert ParentAnswerOutputV4.model_validate(answer).model_dump() == answer
        assert "parentGuidance" in answer and answer["aiGenerated"] is True

    def test_old_v3_path_still_rejects_v4(self):
        with pytest.raises(ValidationError):
            ParentMediaRenderRequest.model_validate(request_v4())

    def test_old_v3_sync_matrix_unchanged(self):
        assert validate_sync_request(_sync_body()) == "planning"
        old = _sync_body()
        old["target"]["input"]["answer"]["parentGuidance"] = "forbidden"
        old["targetDigest"] = digest_of(old["target"])
        with pytest.raises(ChatBridgeValidationError):
            validate_sync_request(old)

    def test_v4_planning_checks_original_spec_and_retains_fields(self):
        body = request_v4(stage="planning")
        plan = fixture("parent.storybook.plan")
        output, error = parse_stage_output(
            "planning",
            json.dumps(plan),
            target=body["target"],
            policy_version=body["policyVersion"],
            limits=body["limits"],
        )
        assert error is None and output == plan
        plan["pages"].pop()
        output, error = parse_stage_output(
            "planning",
            json.dumps(plan),
            target=body["target"],
            policy_version=body["policyVersion"],
            limits=body["limits"],
        )
        assert output is None and error


def one_scene():
    body = request_v4("parent.video")
    body["target"]["plan"]["scenes"] = [body["target"]["plan"]["scenes"][0]]
    body["target"]["input"]["spec"].update(sceneCount=1, durationMs=12000)
    return body


def mutate_case(body, case):
    spec = body["target"]["input"]["spec"]
    scene = body["target"]["plan"]["scenes"][0]
    if case in ("section", "narration", "subtitle"):
        scene[case] = "old"
    elif case == "wrong_policy":
        body["policyVersion"] = "smartbaby.parent-media@6"
    elif case == "wrong_capability":
        body["capability"] = "parent.storybook"
    elif case == "speaker":
        scene["narrationSegments"][0]["speakerId"] = "undeclared"
    elif case == "start":
        scene["narrationSegments"][0]["startMs"] = -1
    elif case == "end":
        scene["narrationSegments"][0]["endMs"] = 12001
    elif case == "empty_interval":
        scene["narrationSegments"][0]["endMs"] = 2000
    elif case == "overlap":
        scene["narrationSegments"][1]["startMs"] = 4999
    elif case == "punctuation":
        scene["captions"][0]["text"] = scene["captions"][0]["text"].replace("，", "")
    elif case == "caption_gap":
        scene["captions"][0]["startMs"] = 1999
    elif case == "caption_endpoint":
        scene["captions"][0]["endMs"] = 4999
    elif case == "narration_disabled":
        spec["narration"] = False
    elif case == "subtitles_disabled":
        spec["subtitles"] = False
    elif case == "narration_missing":
        scene["narrationSegments"] = []
    elif case == "subtitles_missing":
        scene["captions"] = []
    elif case == "duration":
        spec["durationMs"] = 11999
    elif case == "duration_below_count":
        spec.update(sceneCount=2, durationMs=1)
    elif case == "scene_cap":
        scene["captions"] = [copy.deepcopy(scene["captions"][0]) for _ in range(101)]
    elif case == "coercion":
        scene["durationMs"] = "12000"
    elif case == "text_limit":
        body["limits"]["maxTextLength"] = 1


@pytest.mark.unit
class TestV4Cues:
    @pytest.mark.parametrize(
        "case",
        [
            "section",
            "narration",
            "subtitle",
            "wrong_policy",
            "wrong_capability",
            "speaker",
            "start",
            "end",
            "empty_interval",
            "overlap",
            "punctuation",
            "caption_gap",
            "caption_endpoint",
            "narration_disabled",
            "subtitles_disabled",
            "narration_missing",
            "subtitles_missing",
            "duration",
            "duration_below_count",
            "scene_cap",
            "coercion",
            "text_limit",
        ],
    )
    def test_fail_closed(self, case):
        body = one_scene()
        mutate_case(body, case)
        with pytest.raises(ValidationError):
            validate_render(body)

    def test_one_scene_and_split_caption_layout_whitespace(self):
        body = one_scene()
        first = body["target"]["plan"]["scenes"][0]["captions"]
        first[:1] = [
            {"startMs": 2000, "endMs": 3000, "text": "我的手 "},
            {"startMs": 3000, "endMs": 5000, "text": "\ufeff放在这里，"},
        ]
        validate_render(body)

    def test_silent_scene_allowed_with_film_level_flags(self):
        body = request_v4("parent.video")
        body["target"]["plan"]["scenes"][1].update(narrationSegments=[], captions=[])
        validate_render(body)

    def test_disabled_both_accepts_silent_film(self):
        body = one_scene()
        body["target"]["input"]["spec"].update(narration=False, subtitles=False)
        body["target"]["plan"]["scenes"][0].update(narrationSegments=[], captions=[])
        validate_render(body)

    @pytest.mark.parametrize("count,valid", [(1000, True), (1001, False)])
    def test_whole_film_ceiling(self, count, valid):
        body = one_scene()
        spec = body["target"]["input"]["spec"]
        spec.update(sceneCount=11, durationMs=11000)
        template = body["target"]["plan"]["scenes"][0]
        scenes = []
        for i in range(11):
            scene = copy.deepcopy(template)
            n = min(100, max(0, count - i * 100))
            cues = [
                {"startMs": i * 1000 + j, "endMs": i * 1000 + j + 1, "text": "a"}
                for j in range(n)
            ]
            scene.update(
                sceneNumber=i + 1,
                durationMs=1000,
                captions=cues,
                narrationSegments=[dict(c, speakerId="mother") for c in cues],
            )
            scenes.append(scene)
        body["target"]["plan"]["scenes"] = scenes
        if valid:
            validate_render(body)
        else:
            with pytest.raises(ValidationError):
                validate_render(body)

    def test_transport_cues_have_distinct_limits(self):
        output = {
            "assets": [
                {"slot": "video", "mimeType": "video/mp4", "dataBase64": "QQ=="}
            ],
            "captions": [
                {"startMs": 600001, "endMs": 600002, "text": "x" * 2001}
                for _ in range(1000)
            ],
        }
        RenderOutputV4.model_validate(output)
        with pytest.raises(ValidationError):
            RenderOutput.model_validate(output)
        output["captions"].append(output["captions"][0])
        with pytest.raises(ValidationError):
            RenderOutputV4.model_validate(output)


@pytest.mark.parametrize("value", [1, 1.0, "true", False, None])
def test_v4_natural_flags_are_json_true(value):
    answer = fixture("parent.answer.output")
    answer["aiGenerated"] = value
    with pytest.raises(ValidationError):
        ParentAnswerOutputV4.model_validate(answer)


@pytest.mark.parametrize("value", [1, "true", False, None])
def test_v4_async_opt_in_is_json_true(value):
    body = request_v4(stage="planning")
    body["async"] = value
    with pytest.raises(ChatBridgeValidationError):
        validate_sync_request(body)


def test_v4_post_review_does_not_allow_arbitrary_render_mapping():
    body = request_v4(stage="post_review")
    body["target"].update(render={"rogue": 1}, probeEvidence=[])
    body["targetDigest"] = digest_of(body["target"])
    with pytest.raises(ChatBridgeValidationError):
        validate_sync_request(body)


@pytest.mark.parametrize("stage", ["render", "planning"])
@pytest.mark.parametrize("value", [True, False, 1.0, "1", None])
def test_v4_schema_version_requires_exact_integer(stage, value):
    body = request_v4(stage=stage)
    body["schemaVersion"] = value
    if stage == "render":
        with pytest.raises(ValidationError):
            validate_render(body)
    else:
        with pytest.raises(ChatBridgeValidationError):
            validate_sync_request(body)


@pytest.mark.parametrize(
    "capability,other", [("parent.storybook", "scenes"), ("parent.video", "pages")]
)
def test_v4_opposite_null_rejected_in_input_and_planning_output(capability, other):
    body = request_v4(capability, stage="plan_review")
    plan = body["target"]["plan"]
    planning = request_v4(capability, stage="planning")
    output, error = parse_stage_output(
        "planning",
        json.dumps(plan),
        target=planning["target"],
        limits=planning["limits"],
        policy_version=planning["policyVersion"],
        capability=capability,
    )
    assert output == plan and error is None
    plan[other] = None
    body["targetDigest"] = digest_of(body["target"])
    with pytest.raises(
        ChatBridgeValidationError, match="invalid @4 sync request.*plan"
    ):
        validate_sync_request(body, admit=False)
    output, error = parse_stage_output(
        "planning",
        json.dumps(plan),
        target=planning["target"],
        limits=planning["limits"],
        policy_version=planning["policyVersion"],
        capability=capability,
    )
    assert output is None and "exactly one" in error
    body["stage"] = "render"
    with pytest.raises(ValidationError):
        validate_render(body)


@pytest.mark.parametrize(
    "value,valid",
    [
        ("\ufeff", False),
        ("\u0085", True),
        ("\u001c", True),
        ("\u001d", True),
        ("\u001e", True),
        ("\u001f", True),
        ("\u00a0", False),
        ("\u2028", False),
        ("\ufeff文字\u0085", True),
    ],
)
def test_v4_cue_ecmascript_nonblank_preserves_exact_text(value, valid):
    body = one_scene()
    scene = body["target"]["plan"]["scenes"][0]
    scene["narrationSegments"][0]["text"] = value
    scene["captions"][0]["text"] = value
    if valid:
        result = validate_render(body).model_dump(mode="json", exclude_none=True)
        assert result["target"]["plan"]["scenes"][0]["captions"][0]["text"] == value
    else:
        with pytest.raises(ValidationError):
            validate_render(body)


def test_v3_boolean_schema_and_opposite_null_semantics_remain_frozen():
    body = request_v4()
    body["policyVersion"] = "smartbaby.parent-media@3"
    body["schemaVersion"] = True
    body["target"]["plan"]["scenes"] = None
    # These historical @3 semantics are intentionally preserved. The @4 fix
    # neither changes the old model nor reinterprets old stored payloads.
    request = ParentMediaRenderRequest.model_validate(body)
    assert request.schemaVersion == 1
    assert request.target.plan.scenes is None


@pytest.mark.parametrize(
    "text,v3,v4",
    [
        ("\ufeff", True, False),
        ("\u0085", False, True),
        ("\u001c", False, True),
        ("gemini-pro", True, True),
    ],
)
def test_response_metadata_nonblank_is_version_bound(text, v3, v4):
    from src.services.parent_media_contracts import response_metadata_is_complete

    metadata = {"model": text, "responseId": "synthetic:metadata"}
    assert response_metadata_is_complete(metadata, model=text) is v3
    assert (
        response_metadata_is_complete(
            metadata, model=text, policy_version="smartbaby.parent-media@4"
        )
        is v4
    )
    assert (
        response_metadata_is_complete(
            metadata, model=text + "x", policy_version="smartbaby.parent-media@4"
        )
        is False
    )
