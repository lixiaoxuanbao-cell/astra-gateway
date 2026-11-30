"""Pure-function regression coverage for the fixture chat adapter's three routes."""

import json

import pytest

from scripts.media_testline_sync_stub import build_chat_response

pytestmark = pytest.mark.unit


def chat_output(schema, user):
    response = build_chat_response(
        {
            "model": "testline-chat-stub",
            "messages": [
                {
                    "role": "system",
                    "content": "Return JSON matching this schema:\n"
                    + json.dumps(schema),
                },
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
        }
    )
    assert response["model"] == "testline-chat-stub"
    assert len(response["choices"]) == 1
    choice = response["choices"][0]
    assert choice["finish_reason"] == "stop"
    assert choice["message"]["role"] == "assistant"
    return json.loads(choice["message"]["content"])


def test_answer_preserves_question_and_age_range():
    user = {
        "questionCore": " 为什么天是蓝的？\n",
        "ageRange": {"minYears": 4, "maxYears": 6},
    }
    output = chat_output(
        {"type": "object", "properties": {"body": {"type": "string"}}},
        user,
    )
    assert output["questionCore"] == user["questionCore"]
    assert output["ageRange"] == user["ageRange"]
    assert all(output[key] for key in ("body", "parentGuidance", "factBasis"))
    assert output["aiGenerated"] is True
    assert output["shareable"] is True


def test_match_preserves_calibration_and_returns_no_matches():
    output = chat_output(
        {
            "type": "object",
            "properties": {
                "calibrationId": {"type": "string"},
                "matches": {"type": "array"},
            },
        },
        {"calibrationId": "cal-abc-123", "questionCore": "为什么天是蓝的"},
    )
    assert output == {"calibrationId": "cal-abc-123", "matches": []}


def test_safety_answers_use_schema_keys():
    keys = (
        "safe",
        "ageAppropriate",
        "factualBoundary",
        "deidentified",
        "shareable",
        "customSafetyCheck",
    )
    output = chat_output(
        {
            "type": "object",
            "properties": {
                "answers": {
                    "type": "object",
                    "required": list(keys),
                    "properties": {key: {"type": "boolean"} for key in keys},
                }
            },
        },
        {"questionCore": "为什么天是蓝的"},
    )
    assert output == {"answers": {key: True for key in keys}}
