"""
AIService 异步媒体适配器契约 —— gateway 侧 pydantic 镜像。

真源：AIService 仓库 docs/parent-media-async-adapter-contract.md（2026-10-07 冻结版）。
本文件实现契约 §2-§4 的结构校验：字段精确（未知字段非法）、类型、模式、边界。

职责边界：这里只做"形状"校验；语义规则（章节顺序不回退、教学质量等）归
AIService 客户端负责，网关不理解业务（管道只搬运）。
例外：capability↔spec↔pages/scenes 一致性、时长求和、characterIds 引用闭包
这几条会直接决定工单票能否被执行，属于"票据可执行性"，在此校验。
"""

import hashlib
import json
import re
from decimal import Decimal
from typing import Annotated, Any, List, Literal, Optional, Union, cast

from pydantic import AfterValidator
from pydantic import BaseModel as _BaseModel
from pydantic import ConfigDict, Field, field_validator, model_validator


class ContractModel(_BaseModel):
    """契约要求：未知字段一律非法；strict 禁止 "3"→3 / 3.0→3 / true→1 之类的
    宽松类型转换，使校验后的 model_dump 与调用方发送并签名摘要的原始字节同构。"""

    model_config = ConfigDict(extra="forbid", strict=True)


# --- 基础约束（契约 §2 的模式串） ---

_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9:._/-]{0,159}$"
_DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"
_PROMPT_VERSION_PATTERN = r"^[a-z][a-z0-9_.-]*@[1-9][0-9]{0,8}$"
_AMOUNT_PATTERN = r"^(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,18})?$"
_CURRENCY_PATTERN = r"^[A-Z]{3}$"
_CHARACTER_ID_PATTERN = r"^[A-Za-z0-9_-]+$"


def _check_nonblank(value: str) -> str:
    """nonblank 校验但不修改值（canonical digest 必须基于原始字节）。"""
    if not value.strip():
        raise ValueError("must be nonblank")
    return value


def Nonblank(max_length: int) -> type:  # noqa: N802 —— 用作类型注解的工厂
    """构造"非空白且限长"的 str 注解。"""
    return Annotated[
        str,
        Field(min_length=1, max_length=max_length),
        AfterValidator(_check_nonblank),
    ]


IdempotencyKey = Annotated[str, Field(pattern=_KEY_PATTERN)]
Sha256Digest = Annotated[str, Field(pattern=_DIGEST_PATTERN)]
PromptVersion = Annotated[str, Field(pattern=_PROMPT_VERSION_PATTERN, max_length=120)]
AmountString = Annotated[str, Field(pattern=_AMOUNT_PATTERN)]
CurrencyCode = Annotated[str, Field(pattern=_CURRENCY_PATTERN)]
CharacterId = Annotated[str, Field(pattern=_CHARACTER_ID_PATTERN, max_length=200)]


# --- 契约 §3：accepted render input ---


class AgeRange(ContractModel):
    minYears: int = Field(ge=3, le=120)
    maxYears: int = Field(ge=3, le=120)

    @model_validator(mode="after")
    def _min_le_max(self) -> "AgeRange":
        if self.minYears > self.maxYears:
            raise ValueError("minYears must be <= maxYears")
        return self


class FactBasis(ContractModel):
    coreFacts: List[Nonblank(2000)] = Field(min_length=1, max_length=16)  # type: ignore[valid-type]
    boundaries: List[Nonblank(2000)] = Field(min_length=1, max_length=16)  # type: ignore[valid-type]


class Answer(ContractModel):
    body: Nonblank(4000)  # type: ignore[valid-type]
    factBasis: FactBasis


class StorybookSpec(ContractModel):
    pageCount: int = Field(ge=1, le=100)
    width: int = Field(ge=1, le=8192)
    height: int = Field(ge=1, le=8192)
    mimeType: Literal["image/png", "image/jpeg"]


class StorybookSpecAdaptive(ContractModel):
    minPageCount: int = Field(ge=1, le=30)
    maxPageCount: int = Field(ge=1, le=30)
    width: int = Field(ge=64, le=2048)
    height: int = Field(ge=64, le=2048)
    mimeType: Literal["image/png", "image/jpeg"]

    @model_validator(mode="after")
    def _min_le_max(self) -> "StorybookSpecAdaptive":
        if self.minPageCount > self.maxPageCount:
            raise ValueError("minPageCount must be <= maxPageCount")
        return self


class VideoSpec(ContractModel):
    sceneCount: int = Field(ge=3, le=100)
    width: int = Field(ge=2, le=8192, multiple_of=2)
    height: int = Field(ge=2, le=8192, multiple_of=2)
    durationMs: int = Field(ge=1, le=600000)
    fps: int = Field(ge=1, le=120)
    mimeType: Literal["video/mp4"]
    narration: bool
    subtitles: bool


class RenderInput(ContractModel):
    questionCore: Nonblank(2000)  # type: ignore[valid-type]
    ageRange: AgeRange
    answer: Answer
    spec: Union[StorybookSpec, VideoSpec]


# --- 契约 §4：approved plan ---


class PlanCharacter(ContractModel):
    id: CharacterId
    description: Nonblank(1200)  # type: ignore[valid-type]


class CoReading(ContractModel):
    closing: Nonblank(2000)  # type: ignore[valid-type]
    prompt: Nonblank(2000)  # type: ignore[valid-type]
    adultGuidance: Nonblank(2000)  # type: ignore[valid-type]
    conditions: Nonblank(2000)  # type: ignore[valid-type]


class PlanPage(ContractModel):
    pageNumber: int = Field(ge=1, le=100)
    text: Nonblank(2000)  # type: ignore[valid-type]
    visualPrompt: Nonblank(4000)  # type: ignore[valid-type]
    characterIds: List[CharacterId] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def _unique_character_ids(self) -> "PlanPage":
        if len(set(self.characterIds)) != len(self.characterIds):
            raise ValueError("characterIds must be unique within a page")
        return self


class PlanScene(ContractModel):
    sceneNumber: int = Field(ge=1)
    narration: str = Field(max_length=2000)
    subtitle: str = Field(max_length=2000)
    visualPrompt: Nonblank(4000)  # type: ignore[valid-type]
    characterIds: List[CharacterId] = Field(min_length=1, max_length=16)
    durationMs: int = Field(ge=1, le=600000)


class RenderPlan(ContractModel):
    title: Nonblank(300)  # type: ignore[valid-type]
    learningGoal: Nonblank(1200)  # type: ignore[valid-type]
    visualStyle: Nonblank(1200)  # type: ignore[valid-type]
    characters: List[PlanCharacter] = Field(min_length=1, max_length=16)
    continuityNotes: Nonblank(4000)  # type: ignore[valid-type]
    coReading: CoReading
    pages: Optional[List[PlanPage]] = Field(default=None, min_length=1, max_length=100)
    scenes: Optional[List[PlanScene]] = Field(
        default=None, min_length=1, max_length=100
    )

    @model_validator(mode="after")
    def _plan_shape(self) -> "RenderPlan":
        if (self.pages is None) == (self.scenes is None):
            raise ValueError("plan must contain exactly one of pages/scenes")
        ids = [c.id for c in self.characters]
        if len(set(ids)) != len(ids):
            raise ValueError("character ids must be unique")
        declared = set(ids)
        units = self.pages if self.pages is not None else self.scenes
        for cid_list in [p.characterIds for p in units]:
            if len(set(cid_list)) != len(cid_list):
                raise ValueError("characterIds must be unique within a unit")
        for cid in [cid for unit in units for cid in unit.characterIds]:
            if cid not in declared:
                raise ValueError(f"characterIds reference undeclared character: {cid}")
        if self.pages is not None:
            if [p.pageNumber for p in self.pages] != list(
                range(1, len(self.pages) + 1)
            ):
                raise ValueError("pageNumber must be consecutive from 1")
        if self.scenes is not None:
            if [s.sceneNumber for s in self.scenes] != list(
                range(1, len(self.scenes) + 1)
            ):
                raise ValueError("sceneNumber must be consecutive from 1")
        return self


class RenderLimits(ContractModel):
    maxAssetBytes: int = Field(ge=128, le=33554432)
    maxTotalAssetBytes: int = Field(ge=128, le=67108864)
    maxTextLength: int = Field(ge=1, le=20000)

    @model_validator(mode="after")
    def _asset_bounds(self) -> "RenderLimits":
        if self.maxTotalAssetBytes < self.maxAssetBytes:
            raise ValueError("maxTotalAssetBytes must be >= maxAssetBytes")
        return self


class RenderTarget(ContractModel):
    input: RenderInput
    plan: RenderPlan


def check_capability_consistency(
    capability: str, spec: Any, plan: Optional[RenderPlan], limits: RenderLimits
) -> None:
    """capability ↔ spec ↔ pages/scenes 一致性（工单可执行性，非业务语义）。

    plan 为 None 时（input_review / planning 无 plan）只校验 capability↔spec。
    """
    if capability == "parent.storybook":
        if not isinstance(spec, StorybookSpec):
            raise ValueError("parent.storybook requires storybook spec")
        if plan is None:
            return
        if plan.pages is None:
            raise ValueError("parent.storybook requires storybook spec and pages")
        if len(plan.pages) != spec.pageCount:
            raise ValueError("pages length must equal spec.pageCount")
        if [p.pageNumber for p in plan.pages] != list(range(1, len(plan.pages) + 1)):
            raise ValueError("pageNumber must be consecutive from 1")
    else:
        if not isinstance(spec, VideoSpec):
            raise ValueError("parent.video requires video spec")
        if plan is None:
            return
        if plan.scenes is None:
            raise ValueError("parent.video requires video spec and scenes")
        if len(plan.scenes) != spec.sceneCount:
            raise ValueError("scenes length must equal spec.sceneCount")
        if [s.sceneNumber for s in plan.scenes] != list(range(1, len(plan.scenes) + 1)):
            raise ValueError("sceneNumber must be consecutive from 1")
        if sum(s.durationMs for s in plan.scenes) != spec.durationMs:
            raise ValueError("scene durations must sum to spec.durationMs")
        for scene in plan.scenes:
            if spec.narration and not scene.narration.strip():
                raise ValueError("narration required when spec.narration is true")
            if not spec.narration and scene.narration != "":
                raise ValueError("narration must be empty when disabled")
            if spec.subtitles and not scene.subtitle.strip():
                raise ValueError("subtitle required when spec.subtitles is true")
            if not spec.subtitles and scene.subtitle != "":
                raise ValueError("subtitle must be empty when disabled")
    for unit in plan.pages or plan.scenes or []:
        for text_field in ("text", "narration", "subtitle"):
            value = getattr(unit, text_field, None)
            if value is not None and len(value) > limits.maxTextLength:
                raise ValueError(f"{text_field} exceeds limits.maxTextLength")


# --- 契约 §2：提交请求 ---


class ParentMediaRenderRequest(ContractModel):
    schemaVersion: Literal[1]
    requestId: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    idempotency_key: IdempotencyKey
    capability: Literal["parent.storybook", "parent.video"]
    stage: Literal["render"]
    revision: int = Field(ge=0, le=2)
    model: Nonblank(200)  # type: ignore[valid-type]
    policyVersion: Literal["smartbaby.parent-media@3"]
    promptVersion: PromptVersion
    instructions: Annotated[str, Field(min_length=1), AfterValidator(_check_nonblank)]
    targetDigest: Sha256Digest
    target: RenderTarget
    revisionInstructions: List[str]
    provenance: Literal["real", "synthetic_fixture"]
    limits: RenderLimits

    @model_validator(mode="after")
    def _capability_consistency(self) -> "ParentMediaRenderRequest":
        check_capability_consistency(
            self.capability, self.target.input.spec, self.target.plan, self.limits
        )
        return self


# --- 非 render 四阶段：/sync 与 /api/v1/chat-bridge/sync 的完整工单 ---


class InputTarget(ContractModel):
    """input_review / planning 的 target：恰为 {input}。"""

    input: RenderInput


class RenderOutputAsset(ContractModel):
    slot: Annotated[str, Field(pattern=r"^(?:page:[1-9][0-9]*|video)$")]
    mimeType: Literal["image/png", "image/jpeg", "video/mp4"]
    dataBase64: Annotated[str, Field(min_length=1)]


class RenderOutputCaption(ContractModel):
    startMs: int = Field(ge=0)
    endMs: int = Field(gt=0)
    text: Nonblank(20000)  # type: ignore[valid-type]

    @model_validator(mode="after")
    def _valid_bounds(self) -> "RenderOutputCaption":
        if self.endMs <= self.startMs:
            raise ValueError("endMs must be greater than startMs")
        return self


class RenderOutput(ContractModel):
    assets: List[RenderOutputAsset] = Field(min_length=1, max_length=100)
    captions: List[RenderOutputCaption] = Field(default_factory=list, max_length=100)


class ProbeEvidenceItem(ContractModel):
    slot: str
    sha256: Sha256Digest
    byteLength: int = Field(ge=1)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    codec: str
    durationMs: Optional[int] = Field(default=None, ge=1)
    fps: Optional[int] = Field(default=None, ge=1)
    audioTracks: Optional[int] = Field(default=None, ge=0)


class PostReviewTarget(ContractModel):
    """post_review 的 target：恰为 {input,plan,render,probeEvidence}。"""

    input: RenderInput
    plan: RenderPlan
    render: Union[RenderOutput, dict]
    probeEvidence: List[ProbeEvidenceItem]


SYNC_STAGES = ("input_review", "planning", "plan_review", "post_review")


class ParentMediaSyncRequest(ContractModel):
    """@3 非 render 阶段完整工单（AIService ParentMediaGatewayRequest 的镜像）。

    `async` 是传输层 wire 字段（不参与 payload identity，见 chat_bridge_service）。
    """

    schemaVersion: Literal[1]
    requestId: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    idempotency_key: Optional[IdempotencyKey] = None
    async_: Optional[bool] = Field(default=None, alias="async")
    capability: Literal["parent.storybook", "parent.video"]
    stage: Literal["input_review", "planning", "plan_review", "post_review"]
    revision: int = Field(ge=0, le=2)
    model: Nonblank(200)  # type: ignore[valid-type]
    policyVersion: Literal["smartbaby.parent-media@3"]
    promptVersion: PromptVersion
    instructions: Annotated[str, Field(min_length=1), AfterValidator(_check_nonblank)]
    targetDigest: Sha256Digest
    target: Union[InputTarget, RenderTarget, PostReviewTarget]
    revisionInstructions: List[str]
    provenance: Literal["real", "synthetic_fixture"]
    limits: RenderLimits

    @model_validator(mode="after")
    def _stage_target_shape(self) -> "ParentMediaSyncRequest":
        expected = {
            "input_review": InputTarget,
            "planning": InputTarget,
            "plan_review": RenderTarget,
            "post_review": PostReviewTarget,
        }[self.stage]
        if type(self.target) is not expected:
            raise ValueError(f"target shape does not match stage {self.stage}")
        plan = getattr(self.target, "plan", None)
        check_capability_consistency(
            self.capability, self.target.input.spec, plan, self.limits
        )
        return self


# @4 is isolated from the frozen @3 models above. Shared fields have identical
# wire bounds; version-specific scene/spec shapes never use a permissive union.
PARENT_MEDIA_MAX_CUES = 1000

_JS_LAYOUT_WHITESPACE = r"[\u0009-\u000d\u0020\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"


def _check_nonblank_v4(value: str) -> str:
    r"""ECMAScript \S, preserving the original text exactly."""
    if not re.sub(_JS_LAYOUT_WHITESPACE, "", value):
        raise ValueError("must be nonblank")
    return value


def NonblankV4(max_length: int) -> type:  # noqa: N802
    return cast(
        type,
        Annotated[
            str,
            Field(min_length=1, max_length=max_length),
            AfterValidator(_check_nonblank_v4),
        ],
    )


# @4 is the reviewed lane; @5/@6 are the generated-answer lanes (video @5,
# storybook @6, plus storybook @5) that share the same input/plan shapes.
V4PolicyVersion = Literal[
    "smartbaby.parent-media@4",
    "smartbaby.parent-media@5",
    "smartbaby.parent-media@6",
]


def _check_schema_version_v4(value: Any) -> int:
    if type(value) is not int or value != 1:
        raise ValueError("schemaVersion must be JSON integer 1")
    return value


class FactBasisV4(FactBasis):
    coreFacts: List[NonblankV4(2000)] = Field(min_length=1, max_length=16)  # type: ignore[valid-type]
    boundaries: List[NonblankV4(2000)] = Field(min_length=1, max_length=16)  # type: ignore[valid-type]


class AnswerV4(Answer):
    body: NonblankV4(4000)  # type: ignore[valid-type]
    factBasis: FactBasisV4


class PlanCharacterV4(PlanCharacter):
    description: NonblankV4(1200)  # type: ignore[valid-type]


class CoReadingV4(CoReading):
    closing: NonblankV4(2000)  # type: ignore[valid-type]
    prompt: NonblankV4(2000)  # type: ignore[valid-type]
    adultGuidance: NonblankV4(2000)  # type: ignore[valid-type]
    conditions: NonblankV4(2000)  # type: ignore[valid-type]


class PlanPageV4(PlanPage):
    text: NonblankV4(2000)  # type: ignore[valid-type]
    visualPrompt: NonblankV4(4000)  # type: ignore[valid-type]


class RenderOutputCaptionV4(RenderOutputCaption):
    text: NonblankV4(20000)  # type: ignore[valid-type]


class ParentAnswerOutputV4(ContractModel):
    questionCore: NonblankV4(2000)  # type: ignore[valid-type]
    ageRange: AgeRange
    aiGenerated: Literal[True]
    shareable: Literal[True]
    body: NonblankV4(4000)  # type: ignore[valid-type]
    parentGuidance: NonblankV4(4000)  # type: ignore[valid-type]
    factBasis: FactBasisV4

    @field_validator("aiGenerated", "shareable", mode="before")
    @classmethod
    def _strict_true(cls, value: Any) -> bool:
        if value is not True:
            raise ValueError("flag must be JSON true")
        return True


class VideoSpecV4(VideoSpec):
    sceneCount: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def _enough_duration(self) -> "VideoSpecV4":
        if self.durationMs < self.sceneCount:
            raise ValueError("durationMs must be >= sceneCount")
        return self


class RenderInputV4(RenderInput):
    questionCore: NonblankV4(2000)  # type: ignore[valid-type]
    answer: AnswerV4
    spec: Union[StorybookSpecAdaptive, StorybookSpec, VideoSpecV4]


class PlanCaptionV4(ContractModel):
    startMs: int = Field(ge=0, le=600000)
    endMs: int = Field(ge=1, le=600000)
    text: NonblankV4(2000)  # type: ignore[valid-type]


class NarrationSegmentV4(PlanCaptionV4):
    speakerId: CharacterId


class PlanSceneV4(ContractModel):
    sceneNumber: int = Field(ge=1, le=100)
    visualPrompt: NonblankV4(4000)  # type: ignore[valid-type]
    characterIds: List[CharacterId] = Field(min_length=1, max_length=16)
    durationMs: int = Field(ge=1, le=600000)
    narrationSegments: List[NarrationSegmentV4] = Field(max_length=100)
    captions: List[PlanCaptionV4] = Field(max_length=100)


class RenderPlanV4(ContractModel):
    title: NonblankV4(300)  # type: ignore[valid-type]
    learningGoal: NonblankV4(1200)  # type: ignore[valid-type]
    visualStyle: NonblankV4(1200)  # type: ignore[valid-type]
    characters: List[PlanCharacterV4] = Field(min_length=1, max_length=16)
    continuityNotes: NonblankV4(4000)  # type: ignore[valid-type]
    coReading: CoReadingV4
    pages: Optional[List[PlanPageV4]] = Field(
        default=None, min_length=1, max_length=100
    )
    scenes: Optional[List[PlanSceneV4]] = Field(
        default=None, min_length=1, max_length=100
    )

    @model_validator(mode="after")
    def _plan_shape(self) -> "RenderPlanV4":
        present = self.model_fields_set & {"pages", "scenes"}
        if len(present) != 1:
            raise ValueError(
                "plan must contain exactly one pages/scenes field, including null"
            )
        if (self.pages is None) == (self.scenes is None):
            raise ValueError("plan must contain exactly one of pages/scenes")
        ids = [c.id for c in self.characters]
        if len(set(ids)) != len(ids):
            raise ValueError("character ids must be unique")
        declared = set(ids)
        units = self.pages if self.pages is not None else self.scenes
        assert units is not None
        for cid_list in [p.characterIds for p in units]:
            if len(set(cid_list)) != len(cid_list):
                raise ValueError("characterIds must be unique within a unit")
        for cid in [cid for unit in units for cid in unit.characterIds]:
            if cid not in declared:
                raise ValueError(f"characterIds reference undeclared character: {cid}")
        if self.pages is not None:
            if [p.pageNumber for p in self.pages] != list(
                range(1, len(self.pages) + 1)
            ):
                raise ValueError("pageNumber must be consecutive from 1")
        if self.scenes is not None:
            if [s.sceneNumber for s in self.scenes] != list(
                range(1, len(self.scenes) + 1)
            ):
                raise ValueError("sceneNumber must be consecutive from 1")
        return self


def _layout_text(text: str) -> str:
    # Same ECMAScript /\s/gu set as @4 nonblank; never normalize business text.
    return re.sub(_JS_LAYOUT_WHITESPACE, "", text)


def check_capability_consistency_v4(
    capability: str, spec: Any, plan: Optional[RenderPlanV4], limits: RenderLimits
) -> None:
    if capability == "parent.storybook":
        if not isinstance(spec, (StorybookSpec, StorybookSpecAdaptive)):
            raise ValueError("parent.storybook requires storybook spec")
        if plan is not None:
            if plan.pages is None:
                raise ValueError("parent.storybook requires plan.pages")
            if isinstance(spec, StorybookSpecAdaptive):
                if not (spec.minPageCount <= len(plan.pages) <= spec.maxPageCount):
                    raise ValueError(
                        "pages length must stay within spec.minPageCount..spec.maxPageCount"
                    )
            elif len(plan.pages) != spec.pageCount:
                raise ValueError("pages length must equal spec.pageCount")
            if any(len(page.text) > limits.maxTextLength for page in plan.pages):
                raise ValueError("text exceeds limits.maxTextLength")
        return
    if not isinstance(spec, VideoSpecV4):
        raise ValueError("parent.video requires @4 video spec")
    if plan is None:
        return
    if plan.scenes is None or len(plan.scenes) != spec.sceneCount:
        raise ValueError("parent.video requires scenes matching spec.sceneCount")
    declared = {character.id for character in plan.characters}
    scene_start = 0
    narration_count = caption_count = 0
    for scene in plan.scenes:
        scene_end = scene_start + scene.durationMs
        for field in ("narrationSegments", "captions"):
            previous_end = scene_start
            for cue in getattr(scene, field):
                if (
                    not (scene_start <= cue.startMs < cue.endMs <= scene_end)
                    or cue.startMs < previous_end
                ):
                    raise ValueError(
                        "cue intervals must be absolute, ordered, non-overlapping and inside scene"
                    )
                if len(cue.text) > limits.maxTextLength:
                    raise ValueError("cue text exceeds limits.maxTextLength")
                previous_end = cue.endMs
        for segment in scene.narrationSegments:
            if segment.speakerId not in declared:
                raise ValueError("speakerId must reference a declared character")
        if spec.narration and spec.subtitles:
            grouped: List[List[PlanCaptionV4]] = [[] for _ in scene.narrationSegments]
            for caption in scene.captions:
                matches = [
                    i
                    for i, segment in enumerate(scene.narrationSegments)
                    if segment.startMs <= caption.startMs
                    and caption.endMs <= segment.endMs
                ]
                if len(matches) != 1:
                    raise ValueError(
                        "caption must belong to exactly one narration segment"
                    )
                grouped[matches[0]].append(caption)
            for segment, captions in zip(scene.narrationSegments, grouped):
                if (
                    not captions
                    or captions[0].startMs != segment.startMs
                    or captions[-1].endMs != segment.endMs
                    or _layout_text("".join(c.text for c in captions))
                    != _layout_text(segment.text)
                ):
                    raise ValueError(
                        "captions must span narration endpoints and preserve text and punctuation"
                    )
        narration_count += len(scene.narrationSegments)
        caption_count += len(scene.captions)
        scene_start = scene_end
    if scene_start != spec.durationMs:
        raise ValueError("scene durations must sum to spec.durationMs")
    for enabled, count in (
        (spec.narration, narration_count),
        (spec.subtitles, caption_count),
    ):
        if (enabled and count == 0) or (not enabled and count != 0):
            raise ValueError("cue presence must agree with whole-film enablement")
        if count > PARENT_MEDIA_MAX_CUES:
            raise ValueError("whole-film cue count exceeds resource ceiling")


class RenderTargetV4(ContractModel):
    input: RenderInputV4
    plan: RenderPlanV4


class InputTargetV4(ContractModel):
    input: RenderInputV4


class RenderOutputV4(ContractModel):
    # Distinct transport bounds, matching the frozen AI protocol.
    assets: List[RenderOutputAsset] = Field(min_length=1, max_length=100)
    captions: List[RenderOutputCaptionV4] = Field(max_length=PARENT_MEDIA_MAX_CUES)


class PostReviewTargetV4(ContractModel):
    input: RenderInputV4
    plan: RenderPlanV4
    render: RenderOutputV4
    probeEvidence: List[ProbeEvidenceItem]


class ParentMediaRenderRequestV4(ContractModel):
    schemaVersion: Literal[1]
    requestId: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    idempotency_key: IdempotencyKey
    capability: Literal["parent.storybook", "parent.video"]
    stage: Literal["render"]
    revision: int = Field(ge=0, le=2)
    model: NonblankV4(200)  # type: ignore[valid-type]
    policyVersion: V4PolicyVersion
    promptVersion: PromptVersion
    instructions: Annotated[
        str, Field(min_length=1), AfterValidator(_check_nonblank_v4)
    ]
    targetDigest: Sha256Digest
    target: RenderTargetV4
    revisionInstructions: List[str]
    provenance: Literal["real", "synthetic_fixture"]
    limits: RenderLimits

    @field_validator("schemaVersion", mode="before")
    @classmethod
    def _strict_schema_version(cls, value: Any) -> int:
        return _check_schema_version_v4(value)

    @model_validator(mode="after")
    def _capability_consistency(self) -> "ParentMediaRenderRequestV4":
        if (
            self.capability == "parent.video"
            and self.policyVersion == "smartbaby.parent-media@6"
        ):
            raise ValueError("parent.video does not support policyVersion @6")
        check_capability_consistency_v4(
            self.capability, self.target.input.spec, self.target.plan, self.limits
        )
        return self


class ParentMediaSyncRequestV4(ContractModel):
    """@4 非 render 阶段完整工单（AIService ParentMediaGatewayRequest 的镜像）。

    `async` 是传输层 wire 字段（不参与 payload identity，见 chat_bridge_service）。
    """

    schemaVersion: Literal[1]
    requestId: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    idempotency_key: Optional[IdempotencyKey] = None
    async_: Optional[Literal[True]] = Field(default=None, alias="async")
    capability: Literal["parent.storybook", "parent.video"]
    stage: Literal["input_review", "planning", "plan_review", "post_review"]
    revision: int = Field(ge=0, le=2)
    model: NonblankV4(200)  # type: ignore[valid-type]
    policyVersion: V4PolicyVersion
    promptVersion: PromptVersion
    instructions: Annotated[
        str, Field(min_length=1), AfterValidator(_check_nonblank_v4)
    ]
    targetDigest: Sha256Digest
    target: Union[InputTargetV4, RenderTargetV4, PostReviewTargetV4]
    revisionInstructions: List[str]
    provenance: Literal["real", "synthetic_fixture"]
    limits: RenderLimits

    @field_validator("schemaVersion", mode="before")
    @classmethod
    def _strict_schema_version(cls, value: Any) -> int:
        return _check_schema_version_v4(value)

    @field_validator("async_", mode="before")
    @classmethod
    def _strict_async(cls, value: Any) -> bool:
        if value is not True:
            raise ValueError("async must be JSON true when present")
        return True

    @model_validator(mode="after")
    def _stage_target_shape(self) -> "ParentMediaSyncRequestV4":
        expected: type = {
            "input_review": InputTargetV4,
            "planning": InputTargetV4,
            "plan_review": RenderTargetV4,
            "post_review": PostReviewTargetV4,
        }[self.stage]
        if type(self.target) is not expected:
            raise ValueError(f"target shape does not match stage {self.stage}")
        if (
            self.capability == "parent.video"
            and self.policyVersion == "smartbaby.parent-media@6"
        ):
            raise ValueError("parent.video does not support policyVersion @6")
        plan = getattr(self.target, "plan", None)
        check_capability_consistency_v4(
            self.capability, self.target.input.spec, plan, self.limits
        )
        return self


ParentMediaRenderRequestByVersion = Annotated[
    Union[ParentMediaRenderRequest, ParentMediaRenderRequestV4],
    Field(discriminator="policyVersion"),
]
ParentMediaSyncRequestByVersion = Annotated[
    Union[ParentMediaSyncRequest, ParentMediaSyncRequestV4],
    Field(discriminator="policyVersion"),
]


# --- 响应元数据（契约 §5 Response metadata） ---

_RESPONSE_ID_PATTERN = re.compile(_KEY_PATTERN)


class ResponseMetadata(ContractModel):
    model: Nonblank(200)  # type: ignore[valid-type]
    responseId: IdempotencyKey


def response_metadata_is_complete(
    metadata: Any,
    *,
    model: Optional[str] = None,
    policy_version: str = "smartbaby.parent-media@3",
) -> bool:
    """元数据恰含 model/responseId 且格式合法；给定 model 时必须与原请求一致。"""
    if not isinstance(metadata, dict) or set(metadata) != {"model", "responseId"}:
        return False
    mdl = metadata.get("model")
    rid = metadata.get("responseId")
    if not isinstance(mdl, str) or len(mdl) > 200:
        return False
    nonblank = (
        _layout_text(mdl)
        if policy_version != "smartbaby.parent-media@3"
        else mdl.strip()
    )
    if not nonblank:
        return False
    if not (isinstance(rid, str) and _RESPONSE_ID_PATTERN.match(rid)):
        return False
    if model is not None and mdl != model:
        return False
    return True


# 兼容过渡保留，供旧测试/旧方法平滑迁移
receipt_is_complete = response_metadata_is_complete


# --- canonical JSON 与摘要（契约 §2 的 identity 定义，RFC 8785 JCS） ---
#
# 与 AIService packages/contracts/src/canonical-json.ts 的
# canonicalTargetJson / targetSha256 逐字节一致：
#   - 对象键按 UTF-16 码元序排序（补充平面字符按代理对比较，不是码点序）
#   - 数字按 ECMAScript Number::toString 输出（-0 → "0"，指数边界 1e21 / 1e-7）
#   - 字符串用 JSON.stringify 转义；孤立代理项（键/值）一律拒绝
#   - NaN / ±Infinity / 非 JSON 类型 / 循环引用 一律拒绝
#   - 数组保序，不做 Unicode 归一化


class CanonicalJsonError(ValueError):
    """输入不是 RFC 8785 允许的有限、格式良好的纯 JSON 数据。"""


_SURROGATE_RE = re.compile("[\ud800-\udfff]")
# JS 安全整数边界：超出后 JS 的 double 已丢失精度，按 double 序列化才与 TS 摘要一致
_MAX_SAFE_INT = 2**53


def _serialize_string(value: str) -> str:
    if _SURROGATE_RE.search(value):
        raise CanonicalJsonError("Expected well-formed Unicode JSON strings")
    # json.dumps(ensure_ascii=False) 的转义集合 = JSON.stringify：
    # \" \\ \b \f \n \r \t，其余 <0x20 用小写 \u00xx，DEL/非 ASCII 原样。
    return json.dumps(value, ensure_ascii=False)


def _es_number(value: float) -> str:
    """ECMAScript Number::toString(10)（RFC 8785 §3.2.2.3）。"""
    if value != value or value in (float("inf"), float("-inf")):
        raise CanonicalJsonError("Expected finite, plain JSON data")
    if value == 0:
        return "0"  # 含 -0
    sign = "-" if value < 0 else ""
    # repr(float) 是最短往返表示，数字串与 ES 一致；value = int(all_digits) × 10^exp
    _, all_digits, exp = Decimal(repr(abs(value))).as_tuple()
    digits = "".join(str(d) for d in all_digits).rstrip("0")
    k = len(digits)
    n = len(all_digits) + exp  # value = 0.digits × 10^n
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    exp_str = ("+" if e >= 0 else "-") + str(abs(e))
    if k == 1:
        return sign + digits + "e" + exp_str
    return sign + digits[0] + "." + digits[1:] + "e" + exp_str


def _utf16_key(key: str) -> bytes:
    try:
        return key.encode("utf-16-be")
    except UnicodeEncodeError as exc:  # 孤立代理项
        raise CanonicalJsonError("Expected well-formed Unicode JSON strings") from exc


def _serialize(value: Any, ancestors: set) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _serialize_string(value)
    if isinstance(value, int):
        if -_MAX_SAFE_INT <= value <= _MAX_SAFE_INT:
            return str(value)
        return _es_number(float(value))  # JS 解析后即为 double
    if isinstance(value, float):
        return _es_number(value)
    if not isinstance(value, (dict, list)):
        raise CanonicalJsonError("Expected finite, plain JSON data")
    marker = id(value)
    if marker in ancestors:
        raise CanonicalJsonError("Expected acyclic JSON data")
    ancestors.add(marker)
    try:
        if isinstance(value, list):
            return "[" + ",".join(_serialize(item, ancestors) for item in value) + "]"
        for key in value:
            if not isinstance(key, str):
                raise CanonicalJsonError("Expected string JSON object keys")
        ordered = sorted(value, key=_utf16_key)
        return (
            "{"
            + ",".join(
                _serialize_string(key) + ":" + _serialize(value[key], ancestors)
                for key in ordered
            )
            + "}"
        )
    finally:
        ancestors.discard(marker)


def canonical_json(value: Any) -> str:
    """RFC 8785 canonical JSON（与 AIService canonicalTargetJson 逐字节一致）。"""
    return _serialize(value, set())


def digest_of(value: Any) -> str:
    """RFC 8785 canonical JSON 的 UTF-8 字节 sha256，带 sha256: 前缀。"""
    encoded = canonical_json(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def legacy_canonical_json(value: Any) -> str:
    """@3 之前的摘要实现（json.dumps sort_keys）。

    只用于验证**历史持久任务**的 request_digest：旧任务的摘要永不原地改写，
    重放时新旧算法任一吻合即视为同一 payload。新任务一律存 RFC 8785 摘要。
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def legacy_digest_of(value: Any) -> str:
    encoded = legacy_canonical_json(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def digest_matches(stored_digest: str, value: Any) -> bool:
    """存量摘要是否对应 value：先 RFC 8785，再历史算法（只读兼容，不改写）。"""
    try:
        if stored_digest == digest_of(value):
            return True
    except ValueError:
        pass
    try:
        return stored_digest == legacy_digest_of(value)
    except (ValueError, TypeError):  # UnicodeEncodeError 是 ValueError 子类
        return False


# task_id 的合法模式（契约 §2），供路由/工单侧复用
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,159}$")
