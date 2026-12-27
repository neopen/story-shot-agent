"""Finding 路由词表：唯一 canonical 码表、指纹与路由解析。

码表是纯领域数据，不依赖 LLM、Provider 或工作流实现。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from penshot.core.domain.quality_enums import IssueType, RuleType
from penshot.core.domain.quality_loop.models import ReviewDimension, ReviewSeverity

if TYPE_CHECKING:
    from penshot.core.domain.quality_loop.models import SemanticFinding

UNCLASSIFIED_CODE = "UNCLASSIFIED"

STAGES = (
    "parse_script",
    "segment_shot",
    "split_video",
    "convert_prompt",
    "route_model",
)


@dataclass(frozen=True)
class FindingCodeSpec:
    """单个问题码的路由与展示元数据。"""

    code: str
    stage: str | None
    dimension: ReviewDimension
    severity: ReviewSeverity
    root_cause: str
    repair_kind: str
    description: str
    deterministic_checks: tuple[str, ...] = ()
    depends_on_codes: tuple[str, ...] = ()
    report_issue_type: IssueType = IssueType.OTHER


@dataclass(frozen=True)
class FindingRoute:
    """问题码经路由解析后的执行目标。"""

    executor_kind: str
    executor_ref: str | None = None
    rebuild_from: str | None = None
    manual_reason: str | None = None


_DIMENSION_BY_ISSUE: dict[IssueType, ReviewDimension] = {
    IssueType.SCENE: ReviewDimension.FIDELITY,
    IssueType.CHARACTER: ReviewDimension.FIDELITY,
    IssueType.DIALOGUE: ReviewDimension.FIDELITY,
    IssueType.ACTION: ReviewDimension.FIDELITY,
    IssueType.WEATHER: ReviewDimension.FIDELITY,
    IssueType.COMPLETENESS: ReviewDimension.COMPLETENESS,
    IssueType.CONTINUITY: ReviewDimension.CONTINUITY,
    IssueType.DURATION: ReviewDimension.CONTINUITY,
    IssueType.FRAGMENT: ReviewDimension.CONTINUITY,
    IssueType.SHOT: ReviewDimension.CONTINUITY,
    IssueType.PROMPT: ReviewDimension.PROMPT_ALIGNMENT,
    IssueType.TRUNCATION: ReviewDimension.PROMPT_ALIGNMENT,
    IssueType.STYLE: ReviewDimension.PROMPT_ALIGNMENT,
    IssueType.MODEL: ReviewDimension.PROMPT_ALIGNMENT,
    IssueType.AUDIO: ReviewDimension.PROMPT_ALIGNMENT,
    IssueType.FORMAT: ReviewDimension.PRODUCTION_READINESS,
    IssueType.OTHER: ReviewDimension.PRODUCTION_READINESS,
}

# 前缀无法推断所属阶段的规则码显式覆盖。
_RULE_STAGE_OVERRIDES: dict[str, str | None] = {
    "CHARACTER_NOT_IN_SHOTS": "segment_shot",
    "CHARACTER_CLOTHING_INCONSISTENT": "convert_prompt",
    "CHARACTER_APPEARANCE_ERROR": "convert_prompt",
    "APPEARANCE_ANCHOR_POLLUTED": "convert_prompt",
    "ASSET_USAGE_MISSING": "convert_prompt",
    "SHOT_TYPE_PROMPT_MISMATCH": "convert_prompt",
    "CAMERA_MOTION_PROMPT_MISMATCH": "convert_prompt",
    # 通用规则码没有单一目标阶段，归入人工兜底。
    "ID_FORMAT_INVALID": None,
    "TIMESTAMP_INVALID": None,
    "DATA_TYPE_ERROR": None,
    "JSON_PARSE_ERROR": None,
    "FIELD_MISSING": None,
    "CONSISTENCY_GENERAL": None,
    "COLOR_CONSISTENCY": None,
    "LIGHTING_CONSISTENCY": None,
    "COMPOSITION_CONSISTENCY": None,
    "PERSPECTIVE_CONSISTENCY": None,
    "COMPLETENESS_GENERAL": None,
    "METADATA_MISSING": None,
    "REFERENCE_MISSING": None,
    "PERFORMANCE_SLOW": None,
    "RESOURCE_EXHAUSTED": None,
}

_STAGE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("PROMPT_", "convert_prompt"),
    ("NEGATIVE_PROMPT_", "convert_prompt"),
    ("STYLE_", "convert_prompt"),
    ("AUDIO_", "convert_prompt"),
    ("MODEL_", "convert_prompt"),
    ("FRAGMENT_", "split_video"),
    ("SHOT_", "segment_shot"),
    ("SCENE_", "parse_script"),
    ("CHARACTER_", "parse_script"),
    ("DIALOGUE_", "parse_script"),
    ("ACTION_", "parse_script"),
    ("ELEMENT_", "parse_script"),
    ("EMOTION_", "parse_script"),
    ("WEATHER_", "parse_script"),
)


def _stage_for_rule(code: str) -> str | None:
    if code in _RULE_STAGE_OVERRIDES:
        return _RULE_STAGE_OVERRIDES[code]
    for prefix, stage in _STAGE_PREFIXES:
        if code.startswith(prefix):
            return stage
    return None


def _rule_specs() -> list[FindingCodeSpec]:
    specs: list[FindingCodeSpec] = []
    for rule in RuleType:
        specs.append(
            FindingCodeSpec(
                code=rule.code,
                stage=_stage_for_rule(rule.code),
                dimension=_DIMENSION_BY_ISSUE.get(
                    rule.issue_type, ReviewDimension.PRODUCTION_READINESS
                ),
                severity=ReviewSeverity.INFO,
                root_cause=rule.issue_type.value,
                repair_kind="rule",
                description=rule.description,
                report_issue_type=rule.issue_type,
            )
        )
    return specs


def _spec(
    code: str,
    stage: str | None,
    dimension: ReviewDimension,
    severity: ReviewSeverity,
    root_cause: str,
    repair_kind: str,
    description: str,
    *,
    checks: tuple[str, ...] = (),
    depends_on: tuple[str, ...] = (),
    issue_type: IssueType = IssueType.OTHER,
) -> FindingCodeSpec:
    return FindingCodeSpec(
        code=code,
        stage=stage,
        dimension=dimension,
        severity=severity,
        root_cause=root_cause,
        repair_kind=repair_kind,
        description=description,
        deterministic_checks=checks,
        depends_on_codes=depends_on,
        report_issue_type=issue_type,
    )


def _extra_specs() -> list[FindingCodeSpec]:
    D = ReviewDimension
    S = ReviewSeverity
    T = IssueType
    return [
        # 忠实度审计码（忠实度审计器直接产出）
        _spec(
            "SCRIPT_PARSE_COVERAGE_LOW",
            "parse_script",
            D.COMPLETENESS,
            S.WARNING,
            "parse_coverage",
            "manual",
            "解析结果相对原文字数覆盖过低，疑似解析降级或内容丢失。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "SCRIPT_SCENE_HEADER_LOSS",
            "parse_script",
            D.COMPLETENESS,
            S.WARNING,
            "parse_coverage",
            "manual",
            "解析后的场景数少于原文场景标记数，疑似场景丢失或合并。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "SCRIPT_DIALOGUE_LOSS",
            "parse_script",
            D.COMPLETENESS,
            S.WARNING,
            "parse_coverage",
            "manual",
            "解析后的对白数明显少于原文对白行数，疑似对白丢失。",
            issue_type=T.DIALOGUE,
        ),
        _spec(
            "SHOT_SEQUENCE_MISSING",
            "segment_shot",
            D.COMPLETENESS,
            S.BLOCKING,
            "source_coverage",
            "manual",
            "缺少镜头序列，无法验证剧本覆盖情况。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "DUPLICATE_SHOT_ID",
            "segment_shot",
            D.CONTINUITY,
            S.BLOCKING,
            "structure",
            "manual",
            "镜头 ID 重复，下游资产绑定与修复定位会产生歧义。",
            issue_type=T.SHOT,
        ),
        _spec(
            "SHOT_WITHOUT_SOURCE_TRACE",
            "segment_shot",
            D.FIDELITY,
            S.WARNING,
            "traceability",
            "manual",
            "镜头未关联任何原剧本元素，无法证明其剧情来源。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "SCRIPT_SCENE_NOT_COVERED",
            "segment_shot",
            D.COMPLETENESS,
            S.BLOCKING,
            "source_coverage",
            "rebuild",
            "原剧本场景未出现在镜头计划中。",
            issue_type=T.SCENE,
        ),
        _spec(
            "UNKNOWN_SOURCE_ELEMENT_REFERENCE",
            "segment_shot",
            D.FIDELITY,
            S.WARNING,
            "traceability",
            "manual",
            "镜头引用了不存在于当前剧本基线中的元素。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "SCRIPT_EVENT_NOT_COVERED",
            "segment_shot",
            D.FIDELITY,
            S.BLOCKING,
            "source_coverage",
            "rule",
            "剧本事件未被任何镜头引用。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "SCRIPT_DIALOGUE_NOT_COVERED",
            "segment_shot",
            D.FIDELITY,
            S.BLOCKING,
            "source_coverage",
            "rule",
            "剧本对白未被任何镜头引用。",
            issue_type=T.DIALOGUE,
        ),
        _spec(
            "SOURCE_EVENT_ORDER_INVERSION",
            "segment_shot",
            D.FIDELITY,
            S.WARNING,
            "narrative_order",
            "manual",
            "镜头引用顺序与剧本原文顺序不一致。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "DIALOGUE_SPEAKER_REVIEW_REQUIRED",
            "segment_shot",
            D.FIDELITY,
            S.WARNING,
            "semantic_drift",
            "manual",
            "对白原文说话人与镜头主角不一致，需要核对画面与声音角色是否分离。",
            issue_type=T.DIALOGUE,
        ),
        _spec(
            "UNSUPPORTED_PLOT_ADDITION",
            "segment_shot",
            D.FIDELITY,
            S.BLOCKING,
            "unsupported_generation",
            "rule",
            "出现没有原文证据的新增情节。",
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "DIALOGUE_MEANING_DRIFT",
            "segment_shot",
            D.FIDELITY,
            S.WARNING,
            "semantic_drift",
            "rule",
            "对白语义偏离原文。",
            issue_type=T.DIALOGUE,
        ),
        # 基础一致性审计码
        _spec(
            "CHARACTER_ACTION_OWNER_MISMATCH",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "镜头主角与所引用动作的明确执行者不一致。",
            issue_type=T.CHARACTER,
        ),
        _spec(
            "SCRIPT_PROP_NOT_VISIBLE_IN_LINKED_SHOT",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "剧本元素明确涉及的道具未出现在关联镜头描述中。",
            issue_type=T.CONTINUITY,
        ),
        # 语义修复码（LLM patch 通道）
        _spec(
            "SCRIPT_ELEMENT_TEXT_DRIFT",
            "parse_script",
            D.FIDELITY,
            S.WARNING,
            "semantic_drift",
            "semantic",
            "解析出的元素文本偏离原剧本，需要在原文可查的前提下替换元素文本。",
            checks=("script_structure_preserved", "script_element_text_verbatim"),
            issue_type=T.COMPLETENESS,
        ),
        _spec(
            "SHOT_DESCRIPTION_SOURCE_DRIFT",
            "segment_shot",
            D.FIDELITY,
            S.WARNING,
            "semantic_drift",
            "semantic",
            "镜头描述偏离源剧本或遗漏关联源元素，需要在保留镜头结构的前提下修正描述或追加引用。",
            checks=(
                "shot_count_preserved",
                "shot_element_ids_preserved",
                "shot_element_ids_valid",
            ),
            issue_type=T.SHOT,
        ),
        _spec(
            "FRAGMENT_BOUNDARY_MISALIGNED",
            "split_video",
            D.CONTINUITY,
            S.WARNING,
            "semantic_drift",
            "semantic",
            "片段边界切断了连续动作或节奏分配失衡，相邻片段时长与边界需要重新对齐。",
            checks=(
                "fragment_duration_within_bounds",
                "fragment_timeline_contiguous",
                "fragment_element_coverage_preserved",
            ),
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "PROMPT_SOURCE_ACTION_LOST",
            "convert_prompt",
            D.PROMPT_ALIGNMENT,
            S.WARNING,
            "semantic_drift",
            "semantic",
            "提示词有泛化动作描述，但源剧本元素中的具体动作锚点缺失。",
            checks=("source_action_anchor_present",),
            issue_type=T.PROMPT,
        ),
        _spec(
            "PROMPT_VISUAL_DETAIL_LOST",
            "convert_prompt",
            D.COMPLETENESS,
            S.WARNING,
            "semantic_drift",
            "semantic",
            "源场景、道具或角色的关键视觉细节在提示词中缺失。",
            checks=("named_entities_present",),
            issue_type=T.PROMPT,
        ),
        _spec(
            "PROMPT_DIALOGUE_CUE_MISMATCH",
            "convert_prompt",
            D.FIDELITY,
            S.WARNING,
            "semantic_drift",
            "semantic",
            "对白 cue 的说话人、数量或语义与源对白不一致。",
            checks=("dialogue_speaker_set_preserved",),
            issue_type=T.DIALOGUE,
        ),
        # 质量闭环组合/drift 码
        _spec(
            "CONTINUITY_CONFLICT",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "镜头之间存在连续性问题。",
            depends_on=("UNSUPPORTED_PLOT_ADDITION",),
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "PROMPT_ALIGNMENT_DRIFT",
            "convert_prompt",
            D.PROMPT_ALIGNMENT,
            S.WARNING,
            "semantic_drift",
            "manual",
            "提示词与镜头意图发生偏离。",
            depends_on=("DIALOGUE_MEANING_DRIFT",),
            issue_type=T.PROMPT,
        ),
        # 连续性检查问题类型（canonical，进入修复参数前统一大写）
        _spec(
            "APPEARANCE_CHANGE",
            "convert_prompt",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "角色外观发生变化。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "CHARACTER_DISAPPEAR",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "角色突然消失。",
            issue_type=T.CHARACTER,
        ),
        _spec(
            "SCENE_JUMP",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "rule",
            "场景发生跳跃。",
            issue_type=T.SCENE,
        ),
        _spec(
            "SCENE_TOO_FREQUENT",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "场景切换过于频繁。",
            issue_type=T.SCENE,
        ),
        _spec(
            "SCENE_INCONSISTENT",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "场景前后不一致。",
            issue_type=T.SCENE,
        ),
        _spec(
            "ACTION_ILLOGICAL",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "动作不合逻辑。",
            issue_type=T.ACTION,
        ),
        _spec(
            "ACTION_INCOMPLETE",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "动作不完整。",
            issue_type=T.ACTION,
        ),
        _spec(
            "STYLE_SUDDEN_CHANGE",
            "convert_prompt",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "风格突然变化。",
            issue_type=T.STYLE,
        ),
        _spec(
            "TIME_GAP",
            "split_video",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "片段时间存在间隔。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "TIME_OVERLAP",
            "split_video",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "片段时间存在重叠。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "TIME_REVERSE",
            "split_video",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "时间顺序倒流。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "PROP_CHANGE",
            "parse_script",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "道具状态发生变化。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "PROP_DISAPPEAR",
            "parse_script",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "道具突然消失。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "PROP_APPEAR",
            "parse_script",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "道具突然出现。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "LIGHTING_CHANGE",
            "convert_prompt",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "光照发生变化。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "COLOR_INCONSISTENT",
            "convert_prompt",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "色彩前后不一致。",
            issue_type=T.CONTINUITY,
        ),
        _spec(
            "COMPOSITION_BREAK",
            "segment_shot",
            D.CONTINUITY,
            S.WARNING,
            "continuity",
            "manual",
            "构图发生断裂。",
            issue_type=T.CONTINUITY,
        ),
        # 兜底码
        _spec(
            UNCLASSIFIED_CODE,
            None,
            D.FIDELITY,
            S.WARNING,
            "unclassified",
            "manual",
            "未在码表中的问题，只进入人工清单与观测统计。",
        ),
    ]


def _build_catalog() -> dict[str, FindingCodeSpec]:
    catalog: dict[str, FindingCodeSpec] = {}
    for spec in [*_rule_specs(), *_extra_specs()]:
        if spec.code in catalog:
            raise ValueError(f"Finding 码重复定义：{spec.code}")
        catalog[spec.code] = spec
    return catalog


FINDING_CODES: dict[str, FindingCodeSpec] = _build_catalog()

# 阶段 1–4 仍由既有 repair_params 阶段修复分支消费的规则码（迁移期映射，阶段 5 删除）。
LEGACY_STAGE_REPAIR_CODES: frozenset[str] = frozenset(
    {
        # parse_script
        "SCENE_INSUFFICIENT",
        "SCENE_MISSING",
        "CHARACTER_MISSING",
        # segment_shot
        "SHOT_INSUFFICIENT",
        "SHOT_DURATION_TOO_LONG",
        "SHOT_REPETITIVE",
        "SCENE_JUMP",
        # split_video
        "FRAGMENT_TIME_GAP",
        "TIME_GAP",
        "FRAGMENT_OVERLAP",
        "TIME_OVERLAP",
        "FRAGMENT_NO_CONTINUITY",
        "FRAGMENT_CONTINUITY_BROKEN",
        # convert_prompt
        "PROMPT_EMPTY",
        "PROMPT_MISSING",
        "PROMPT_TOO_LONG",
        "PROMPT_TOO_SHORT",
        "PROMPT_TRUNCATED",
        "PROMPT_INCOMPLETE",
        "TEXT_TRUNCATED",
        "STYLE_INCONSISTENT",
        "STYLE_MISSING",
        "STYLE_INVALID",
        "STYLE_SUDDEN_CHANGE",
        "LIGHTING_CHANGE",
        "COLOR_INCONSISTENT",
        "NEGATIVE_PROMPT_MISSING",
        "NEGATIVE_PROMPT_INSUFFICIENT",
        "AUDIO_PROMPT_MISSING",
        "AUDIO_PROMPT_TOO_SHORT",
        "AUDIO_DURATION_MISMATCH",
        "AUDIO_MISSING",
        "AUDIO_TOO_SHORT",
    }
)


def normalize_code(raw: str | None) -> str:
    """把外部码归一化为 canonical 码；未命中码表统一归入 UNCLASSIFIED。"""
    code = str(raw or "").strip().upper()
    if code in FINDING_CODES:
        return code
    return UNCLASSIFIED_CODE


def get_finding_spec(code: str | None) -> FindingCodeSpec | None:
    """按 canonical 码取 spec；未知码返回 None（调用方应使用 normalize_code）。"""
    return FINDING_CODES.get(str(code or "").strip().upper())


def derive_fingerprint(code: str, target_refs: Iterable[str]) -> str:
    """系统派生指纹：只含 canonical 码与排序后的目标引用，不含任何自由文本。"""
    refs = ",".join(
        sorted({str(ref).strip() for ref in target_refs if str(ref).strip()})
    )
    digest = hashlib.sha256(f"{code}|{refs}".encode()).hexdigest()
    return f"sha256:{digest}"


def resolve_route(
    finding: SemanticFinding,
    *,
    registry: Any | None = None,
    llm_enabled: bool = False,
) -> FindingRoute:
    """按码表解析执行通道：manual → rebuild → rule（注册表/迁移期）→ semantic（LLM）。"""
    spec = get_finding_spec(finding.code)
    if spec is None or spec.repair_kind == "manual":
        return FindingRoute(
            executor_kind="manual",
            manual_reason=("unknown_code" if spec is None else "manual_code"),
        )
    if spec.repair_kind == "rebuild":
        return FindingRoute(executor_kind="rebuild", rebuild_from=spec.stage)
    if spec.repair_kind == "rule":
        if registry is not None and registry.has_executor(spec.code):
            return FindingRoute(executor_kind="rule", executor_ref=spec.code)
        if spec.code in LEGACY_STAGE_REPAIR_CODES and spec.stage:
            return FindingRoute(
                executor_kind="legacy_rule",
                executor_ref=f"stage_repair:{spec.stage}",
            )
        return FindingRoute(executor_kind="manual", manual_reason="no_executor")
    if spec.repair_kind == "semantic":
        if finding.source == "llm_audit" and llm_enabled and spec.stage:
            return FindingRoute(
                executor_kind="llm",
                executor_ref=f"llm:{spec.stage}",
            )
        return FindingRoute(
            executor_kind="manual",
            manual_reason="llm_disabled_or_non_llm_source",
        )
    return FindingRoute(executor_kind="manual", manual_reason="unsupported_kind")


__all__ = [
    "FINDING_CODES",
    "LEGACY_STAGE_REPAIR_CODES",
    "STAGES",
    "UNCLASSIFIED_CODE",
    "FindingCodeSpec",
    "FindingRoute",
    "derive_fingerprint",
    "get_finding_spec",
    "normalize_code",
    "resolve_route",
]
