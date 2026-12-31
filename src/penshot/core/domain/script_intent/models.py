"""剧本意图、来源约束与忠实度报告模型。

这些模型只表达剧本中可追溯的事实，不把模型推断提升为原文事实。
"""

from enum import Enum

from pydantic import BaseModel, Field


class ScriptConstraintType(str, Enum):
    MUST_PRESERVE = "must_preserve"
    MUST_NOT_INVENT = "must_not_invent"
    OPTIONAL = "optional"
    INTERPRETATION = "interpretation"


class IssueSeverity(str, Enum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


class ScriptConstraint(BaseModel):
    constraint_id: str
    constraint_type: ScriptConstraintType
    subject_ref: str
    description: str


class ScriptDialogue(BaseModel):
    dialogue_id: str
    source_element_id: str
    scene_id: str
    sequence: int
    speaker: str | None = None
    text: str
    target_character: str | None = None


class ScriptEvent(BaseModel):
    event_id: str
    source_element_id: str
    scene_id: str
    sequence: int
    event_type: str
    content: str
    character: str | None = None
    target_character: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class ScriptIntent(BaseModel):
    """从 ParsedScript 构建的、可追溯的剧本事实基线。"""

    schema_version: str = "1.0.0"
    script_id: str
    title: str | None = None
    events: list[ScriptEvent] = Field(default_factory=list)
    dialogues: list[ScriptDialogue] = Field(default_factory=list)
    constraints: list[ScriptConstraint] = Field(default_factory=list)
    scene_order: list[str] = Field(default_factory=list)
    character_names: list[str] = Field(default_factory=list)
    source_element_ids: list[str] = Field(default_factory=list)
    # 原始剧本侧的规模基线：用于发现“解析降级吞掉原文”这类结构性丢失。
    raw_script_char_count: int = 0
    raw_script_scene_marker_count: int = 0
    raw_script_dialogue_line_count: int = 0
    parsed_char_count: int = 0


class FidelityIssue(BaseModel):
    issue_id: str
    code: str
    severity: IssueSeverity
    message: str
    source_refs: list[str] = Field(default_factory=list)
    output_refs: list[str] = Field(default_factory=list)
    evidence: dict = Field(default_factory=dict)
    repair_hint: str | None = None


class FidelityReport(BaseModel):
    schema_version: str = "1.0.0"
    status: str = "passed"
    score: float = Field(default=100.0, ge=0.0, le=100.0)
    source_event_count: int = 0
    covered_event_count: int = 0
    source_dialogue_count: int = 0
    covered_dialogue_count: int = 0
    event_coverage: float = 1.0
    dialogue_coverage: float = 1.0
    source_scene_count: int = 0
    covered_scene_count: int = 0
    scene_coverage: float = 1.0
    source_char_count: int = 0
    parsed_char_count: int = 0
    content_coverage: float = 1.0
    issues: list[FidelityIssue] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    @property
    def blocking_count(self) -> int:
        return sum(i.severity == IssueSeverity.BLOCKING for i in self.issues)

    @property
    def warning_count(self) -> int:
        return sum(i.severity == IssueSeverity.WARNING for i in self.issues)
