"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: rule_models.py
@Description: 规则解析器内部工作模型
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/9/17
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from penshot.agents.base.base_models import ElementType
from penshot.agents.script_parser.script_parser_models import BaseElement

if TYPE_CHECKING:
    from penshot.agents.script_parser.rule_parser.config_vocabulary import (
        RuleVocabulary,
    )


class LineKind(str, Enum):
    """剧本行的语法角色"""

    SCENE_HEADING = "scene_heading"
    CHARACTER = "character"
    TRANSITION = "transition"
    PARENTHETICAL = "parenthetical"
    ACTION = "action"
    EMPTY = "empty"


@dataclass
class LineToken:
    """预处理后的剧本行"""

    index: int
    raw: str
    text: str
    kind: LineKind = LineKind.ACTION
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def is_blank(self) -> bool:
        return not self.text


@dataclass
class LineMatch:
    """行分类命中结果，由 LineClassifier 返回"""

    kind: LineKind
    payload: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.8


@dataclass
class ElementDraft:
    """元素草稿 - 分段阶段产出，随后由 ElementBuilder 转换为 BaseElement"""

    type: ElementType
    content: str
    source_line: int = 0
    character: str | None = None
    target_character: str | None = None
    description: str | None = None
    emotion: str | None = None
    intensity: float | None = None
    duration: float | None = None
    confidence: float = 0.8


@dataclass
class SceneDraft:
    """场景草稿 - 分段阶段产出的中间场景，供属性规则和实体规则扫描"""

    index: int
    id: str
    heading: str = ""
    heading_payload: dict[str, Any] = field(default_factory=dict)
    location: str = ""
    time_of_day: str | None = None
    weather: str | None = None
    atmosphere: str = "neutral"
    scene_type: str = "outdoor"
    description: str | None = None
    drafts: list[ElementDraft] = field(default_factory=list)
    elements: list[BaseElement] = field(default_factory=list)
    body_text: str = ""
    meta_text: str = ""
    line_start: int = 0
    line_end: int = 0
    has_dialogue: bool = False
    has_voiceover: bool = False
    env_sounds: list[str] = field(default_factory=list)


@dataclass
class SegmentResult:
    """分段结果"""

    scenes: list[SceneDraft] = field(default_factory=list)
    title: str | None = None
    diagnostics: "RuleDiagnostics" = field(default_factory=lambda: RuleDiagnostics())


@dataclass
class PropCandidate:
    """道具候选 - 同一道具在多个场景命中后合并为 PropItem"""

    name: str
    scene_id: str
    description: str = ""
    color: str | None = None
    importance: str = "medium"
    marker: str | None = None
    appears_in: list[str] = field(default_factory=list)


@dataclass
class OutfitCandidate:
    """服装候选 - 同一角色的同类服装合并为 CharacterOutfit"""

    character: str
    description: str
    scene_id: str
    color: str | None = None
    style: str | None = None
    material: str | None = None
    keyword: str | None = None


@dataclass
class LocationCandidate:
    """地点候选 - 同一地点合并为 LocationItem"""

    name: str
    scene_id: str
    description: str = ""
    visual_cues: list[str] = field(default_factory=list)


@dataclass
class RuleDiagnostics:
    """规则解析诊断信息 - 用于调试与质量审计，不进入 ParsedScript 模型"""

    lines_total: int = 0
    classifier_hits: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def record_hit(self, kind: LineKind) -> None:
        """记录一次行分类命中"""
        self.classifier_hits[kind.value] = self.classifier_hits.get(kind.value, 0) + 1

    def note(self, message: str) -> None:
        """记录一条诊断说明"""
        self.notes.append(message)


@dataclass
class ParseContext:
    """解析上下文 - 在各规则之间传递的共享状态"""

    raw_text: str
    vocabulary: "RuleVocabulary"
    title: str | None = None
    scenes: list[SceneDraft] = field(default_factory=list)
    tokens: list[LineToken] = field(default_factory=list)
    diagnostics: RuleDiagnostics = field(default_factory=lambda: RuleDiagnostics())

    def scene_texts(self) -> list[str]:
        """所有场景正文，用于全局实体抽取"""
        return [scene.body_text for scene in self.scenes]

    def scene_texts_with_meta(self) -> list[str]:
        """场景正文与场记值，用于抽取「关键道具：」这类场记里提到的实体"""
        return [f"{scene.body_text} {scene.meta_text}" for scene in self.scenes]

    def scene_of_line(self, line_index: int) -> SceneDraft | None:
        """按元素来源行号反查所属场景"""
        for scene in self.scenes:
            if any(draft.source_line == line_index for draft in scene.drafts):
                return scene
        return None
