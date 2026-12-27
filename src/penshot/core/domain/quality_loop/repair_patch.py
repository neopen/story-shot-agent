"""convert_prompt 阶段的受约束 patch 模型与应用逻辑。

patch 协议只支持字段整值替换，不允许新增/删除片段或修改白名单外字段。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from penshot.core.domain.prompt_converter_models import (
    AIAudioDialogueCue,
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
from penshot.core.domain.quality_loop.models import SemanticFinding

_MAX_PROMPT_CHARS = 4000


class PatchValidationError(ValueError):
    """patch 不符合阶段白名单或确定性约束。"""


class ConvertCuePatch(BaseModel):
    """对白 cue 的替换内容；只允许改 text / delivery，说话人集合不增不减。"""

    model_config = ConfigDict(extra="forbid")

    speaker_id: str
    text: str | None = None
    delivery: str | None = None


class ConvertAudioPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dialogue_cues: list[ConvertCuePatch] | None = None


class ConvertPromptPatch(BaseModel):
    """convert_prompt 阶段 patch 白名单。"""

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = None
    negative_prompt: str | None = None
    dialogue_cues: list[ConvertCuePatch] | None = None
    audio: ConvertAudioPatch | None = None

    @model_validator(mode="after")
    def _validate_patch(self) -> ConvertPromptPatch:
        if (
            self.prompt is None
            and self.negative_prompt is None
            and self.dialogue_cues is None
            and (self.audio is None or self.audio.dialogue_cues is None)
        ):
            raise ValueError("patch 至少需要修改一个字段")
        if (
            self.dialogue_cues is not None
            and self.audio is not None
            and self.audio.dialogue_cues is not None
        ):
            raise ValueError("dialogue_cues 与 audio.dialogue_cues 只能提供其一")
        return self

    def normalized_cues(self) -> list[ConvertCuePatch] | None:
        if self.dialogue_cues is not None:
            return list(self.dialogue_cues)
        if self.audio is not None and self.audio.dialogue_cues is not None:
            return list(self.audio.dialogue_cues)
        return None


class ConvertPromptPatchResponse(BaseModel):
    """LLM 修复执行器的严格响应 schema。"""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    target_id: str
    expected_revision: int
    patch: ConvertPromptPatch
    reason: str = ""


@dataclass
class ConvertPatchApplyResult:
    instructions: AIVideoInstructions
    modified_refs: list[str] = field(default_factory=list)
    changed_fields: list[str] = field(default_factory=list)


def _validate_text(value: str | None, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise PatchValidationError(f"{field_name} 不能为空")
    if len(text) > _MAX_PROMPT_CHARS:
        raise PatchValidationError(f"{field_name} 超过长度上限 {_MAX_PROMPT_CHARS}")
    return text


def apply_convert_prompt_patch(
    instructions: AIVideoInstructions,
    target_id: str,
    patch: ConvertPromptPatch,
) -> ConvertPatchApplyResult:
    """把 patch 应用到隔离副本；不直接修改传入对象。"""
    copied = instructions.model_copy(deep=True)
    fragment = next(
        (item for item in copied.fragments if item.fragment_id == target_id), None
    )
    if fragment is None:
        raise PatchValidationError(f"target_not_found:{target_id}")

    changed: list[str] = []
    if patch.prompt is not None:
        prompt_text = _validate_text(patch.prompt, "prompt")
        if prompt_text != fragment.prompt:
            fragment.prompt = prompt_text
            changed.append("prompt")

    if patch.negative_prompt is not None:
        negative_text = _validate_text(patch.negative_prompt, "negative_prompt")
        if negative_text != fragment.negative_prompt:
            fragment.negative_prompt = negative_text
            changed.append("negative_prompt")

    cues = patch.normalized_cues()
    if cues is not None:
        if not cues:
            raise PatchValidationError("dialogue_cues 不能为空列表")
        audio = fragment.audio
        if audio is None:
            raise PatchValidationError("audio_missing")
        original_cues = list(audio.dialogue_cues)
        if not original_cues:
            raise PatchValidationError("dialogue_cues_missing")
        original_by_speaker = {cue.speaker_id: cue for cue in original_cues}
        original_speakers = set(original_by_speaker)
        new_speakers = {cue.speaker_id for cue in cues}
        if new_speakers != original_speakers:
            raise PatchValidationError("dialogue_speaker_set_preserved_failed")
        updated_cues: list[AIAudioDialogueCue] = []
        for cue in cues:
            original = original_by_speaker[cue.speaker_id]
            text = (
                _validate_text(cue.text, "dialogue_cues.text")
                if cue.text is not None
                else original.text
            )
            if not text.strip():
                raise PatchValidationError("dialogue_cues.text 不能为空")
            delivery = cue.delivery if cue.delivery is not None else original.delivery
            updated_cues.append(
                AIAudioDialogueCue(
                    speaker_id=cue.speaker_id,
                    text=text,
                    delivery=delivery,
                    language=original.language,
                )
            )
        before_dump = [cue.model_dump() for cue in original_cues]
        after_dump = [cue.model_dump() for cue in updated_cues]
        if before_dump != after_dump:
            audio.dialogue_cues = updated_cues
            changed.append("audio.dialogue_cues")

    return ConvertPatchApplyResult(
        instructions=copied,
        modified_refs=[target_id] if changed else [],
        changed_fields=changed,
    )


def patch_summary(patch: ConvertPromptPatch) -> dict[str, Any]:
    """生成可写入账本的 patch 摘要（不含完整正文）。"""
    summary: dict[str, Any] = {}
    if patch.prompt is not None:
        summary["prompt"] = str(patch.prompt)[:80]
    if patch.negative_prompt is not None:
        summary["negative_prompt"] = str(patch.negative_prompt)[:80]
    cues = patch.normalized_cues()
    if cues is not None:
        summary["dialogue_cues"] = [
            {
                "speaker_id": cue.speaker_id,
                "text": str(cue.text or "")[:80],
                "delivery": cue.delivery,
            }
            for cue in cues[:6]
        ]
    return summary


def _source_texts(
    finding: SemanticFinding, source_elements: dict[str, dict[str, Any]] | None
) -> list[str]:
    texts: list[str] = []
    evidence = finding.evidence or {}
    source_excerpt = str(evidence.get("source_excerpt") or "").strip()
    if source_excerpt:
        texts.append(source_excerpt)
    for ref in finding.source_refs:
        info = (source_elements or {}).get(ref)
        if isinstance(info, dict):
            content = str(info.get("content") or "").strip()
            if content:
                texts.append(content)
    return texts


def _phrases(text: str) -> list[str]:
    parts = re.split(r"[。！？；，、,.!?;:\n\r\t]+", text)
    phrases = [part.strip() for part in parts if len(part.strip()) >= 2]
    stripped = text.strip()
    if len(stripped) >= 2 and stripped not in phrases:
        phrases.insert(0, stripped)
    return phrases


def _named_terms(text: str) -> list[str]:
    terms: list[str] = []
    for match in re.finditer(
        r"[\"'“”「」《》]([^\"'“”「」《》]{1,24})[\"'“”「」《》]"
        r"|[A-Za-z][A-Za-z0-9_-]{1,}"
        r"|\d+(?:\.\d+)?",
        text,
    ):
        value = next((item for item in match.groups() if item), None) or match.group(0)
        value = value.strip()
        if value:
            terms.append(value)
    for part in re.split(r"[。！？；，、,.!?;:\s]+", text):
        part = part.strip()
        if 2 <= len(part) <= 8:
            terms.append(part)
    return list(dict.fromkeys(terms))


def deterministic_check_results(
    code: str,
    *,
    fragment: AIVideoPrompt,
    finding: SemanticFinding,
    baseline_fragment: AIVideoPrompt | None = None,
    source_elements: dict[str, dict[str, Any]] | None = None,
) -> dict[str, bool]:
    """执行码表声明的确定性检查，供复审裁决使用。"""
    spec = spec_for_code(code)
    prompt = fragment.prompt or ""
    source_texts = _source_texts(finding, source_elements)
    results: dict[str, bool] = {}
    for check in spec.deterministic_checks:
        if check == "source_action_anchor_present":
            anchors = [
                phrase
                for text in source_texts
                for phrase in _phrases(text)
                if len(phrase) >= 2
            ]
            results[check] = (
                True if not anchors else any(anchor in prompt for anchor in anchors)
            )
        elif check == "named_entities_present":
            terms = [
                term
                for text in source_texts
                for term in _named_terms(text)
                if len(term) >= 2
            ]
            results[check] = (
                True if not terms else any(term in prompt for term in terms)
            )
        elif check == "dialogue_speaker_set_preserved":
            baseline_audio = baseline_fragment.audio if baseline_fragment else None
            current_audio = fragment.audio
            baseline_speakers = {
                cue.speaker_id
                for cue in (baseline_audio.dialogue_cues if baseline_audio else [])
            }
            current_speakers = {
                cue.speaker_id
                for cue in (current_audio.dialogue_cues if current_audio else [])
            }
            results[check] = baseline_speakers == current_speakers
        else:
            results[check] = True
    return results


__all__ = [
    "ConvertAudioPatch",
    "ConvertCuePatch",
    "ConvertPatchApplyResult",
    "ConvertPromptPatch",
    "ConvertPromptPatchResponse",
    "PatchValidationError",
    "apply_convert_prompt_patch",
    "deterministic_check_results",
    "patch_summary",
]
