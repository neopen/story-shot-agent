"""阶段 1 验收：Finding 码表、归一化、指纹、路由、投影与 LLM 审计契约。"""

import pytest

from penshot.agents.quality_validator.agent import QualityAuditorAgent
from penshot.agents.quality_validator.llm_quality_auditor import LLMQualityAuditor
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_enums import IssueType, RuleType
from penshot.core.domain.quality_loop import (
    FINDING_CODES,
    SemanticFinding,
    derive_fingerprint,
    finding_from_violation,
    get_finding_spec,
    normalize_code,
    normalize_finding,
    normalize_semantic_result,
    project_finding_to_violation,
    spec_for_code,
)
from penshot.core.domain.quality_loop.models import (
    ReviewDimension,
    ReviewSeverity,
)
from penshot.core.domain.quality_loop.semantic_review import merge_semantic_reviews
from penshot.core.domain.quality_models import (
    BasicViolation,
    QualityAuditReport,
    QualityRepairParams,
)
from penshot.engine.community.workflow.workflow_models import PipelineNode


class _Registry:
    def __init__(self, codes):
        self.codes = set(codes)

    def has_executor(self, code: str) -> bool:
        return code in self.codes


def test_code_catalog_is_unique_canonical_and_covered_by_stages():
    assert len(FINDING_CODES) == len(set(FINDING_CODES))
    for code, spec in FINDING_CODES.items():
        assert spec.code == code
        assert code == code.strip().upper()
        assert " " not in code
        assert spec.stage is None or spec.stage in {
            "parse_script",
            "segment_shot",
            "split_video",
            "convert_prompt",
            "route_model",
        }
        assert isinstance(spec.dimension, ReviewDimension)
        assert isinstance(spec.severity, ReviewSeverity)
        if spec.repair_kind == "semantic":
            assert spec.deterministic_checks, f"{code} 缺少确定性检查"
            assert spec.stage in {
                "parse_script",
                "segment_shot",
                "split_video",
                "convert_prompt",
            }
    for rule in RuleType:
        assert rule.code == rule.code.strip().upper()
        assert get_finding_spec(rule.code) is not None


def test_unknown_or_missing_code_falls_into_unclassified():
    assert normalize_code("not_a_real_code") == "UNCLASSIFIED"
    assert normalize_code("") == "UNCLASSIFIED"
    assert normalize_code(None) == "UNCLASSIFIED"
    assert normalize_code(" prompt_empty ") == "PROMPT_EMPTY"
    assert spec_for_code("prompt_empty").code == "PROMPT_EMPTY"
    assert get_finding_spec("not_a_real_code") is None


def test_resolve_route_covers_manual_rebuild_rule_and_semantic():
    from penshot.core.domain.quality_loop.finding_codes import resolve_route

    manual = resolve_route(SemanticFinding(code="APPEARANCE_CHANGE", message="m"))
    assert manual.executor_kind == "manual"
    assert manual.manual_reason == "manual_code"

    rebuild = resolve_route(
        SemanticFinding(code="SCRIPT_SCENE_NOT_COVERED", message="m")
    )
    assert rebuild.executor_kind == "rebuild"
    assert rebuild.rebuild_from == "segment_shot"

    registry = _Registry({"SCRIPT_EVENT_NOT_COVERED"})
    rule = resolve_route(
        SemanticFinding(code="SCRIPT_EVENT_NOT_COVERED", message="m"),
        registry=registry,
    )
    assert rule.executor_kind == "rule"
    assert rule.executor_ref == "SCRIPT_EVENT_NOT_COVERED"

    no_registry = resolve_route(SemanticFinding(code="PROMPT_EMPTY", message="m"))
    assert no_registry.executor_kind == "manual"
    assert no_registry.manual_reason == "no_executor"

    registered_rule = resolve_route(
        SemanticFinding(code="PROMPT_EMPTY", message="m"),
        registry=_Registry({"PROMPT_EMPTY"}),
    )
    assert registered_rule.executor_kind == "rule"
    assert registered_rule.executor_ref == "PROMPT_EMPTY"

    no_executor = resolve_route(
        SemanticFinding(code="SCRIPT_DIALOGUE_NOT_COVERED", message="m")
    )
    assert no_executor.executor_kind == "manual"
    assert no_executor.manual_reason == "no_executor"

    semantic_llm = resolve_route(
        SemanticFinding(
            code="PROMPT_SOURCE_ACTION_LOST", message="m", source="llm_audit"
        ),
        llm_enabled=True,
    )
    assert semantic_llm.executor_kind == "llm"
    assert semantic_llm.executor_ref == "llm:convert_prompt"

    semantic_disabled = resolve_route(
        SemanticFinding(
            code="PROMPT_SOURCE_ACTION_LOST", message="m", source="llm_audit"
        ),
        llm_enabled=False,
    )
    assert semantic_disabled.executor_kind == "manual"

    semantic_rule_source = resolve_route(
        SemanticFinding(code="PROMPT_SOURCE_ACTION_LOST", message="m", source="rule"),
        llm_enabled=True,
    )
    assert semantic_rule_source.executor_kind == "manual"

    unclassified = resolve_route(SemanticFinding(code="UNCLASSIFIED", message="m"))
    assert unclassified.executor_kind == "manual"


def test_rewording_preserves_fingerprint_but_target_change_does_not():
    first = normalize_finding(
        {
            "code": "PROMPT_SOURCE_ACTION_LOST",
            "message": "第一次措辞：动作缺失",
            "severity": "WARNING",
            "target_refs": ["frag_001"],
            "source_refs": ["elem_001"],
            "evidence": {"target_excerpt": "站在窗边"},
            "expected": "写出塞信封动作",
        }
    )
    second = normalize_finding(
        {
            "code": "prompt_source_action_lost",
            "message": "复审改写后的措辞：具体动作没有体现",
            "severity": "BLOCKING",
            "target_refs": ["frag_001"],
            "source_refs": ["elem_001"],
            "evidence": {"target_excerpt": "男子站在窗边"},
            "expected": "必须保留把信封塞进内袋的动作",
        }
    )
    moved = normalize_finding(
        {
            "code": "PROMPT_SOURCE_ACTION_LOST",
            "message": "另一个片段",
            "target_refs": ["frag_002"],
        }
    )

    assert first.fingerprint == second.fingerprint
    assert first.fingerprint == derive_fingerprint(
        "PROMPT_SOURCE_ACTION_LOST", ["frag_001"]
    )
    assert moved.fingerprint != first.fingerprint

    baseline = SemanticFinding(
        code="PROMPT_SOURCE_ACTION_LOST",
        message="旧描述",
        severity=ReviewSeverity.BLOCKING,
        target_refs=["frag_001"],
    )
    reworded = SemanticFinding(
        code="PROMPT_SOURCE_ACTION_LOST",
        message="复审后的新描述",
        severity=ReviewSeverity.BLOCKING,
        target_refs=["frag_001"],
    )
    assert baseline.fingerprint == reworded.fingerprint


def test_severity_normalization_only_escalates_and_projection_maps_fields():
    info = normalize_finding(
        {"code": "PROMPT_EMPTY", "message": "m", "severity": "info"}
    )
    assert info.severity == ReviewSeverity.INFO

    escalated = normalize_finding(
        {"code": "PROMPT_EMPTY", "message": "m", "severity": "MAJOR"}
    )
    assert escalated.severity == ReviewSeverity.BLOCKING

    floor = normalize_finding(
        {"code": "PROMPT_SOURCE_ACTION_LOST", "message": "m", "severity": "info"}
    )
    assert floor.severity == ReviewSeverity.WARNING
    assert floor.stage == "convert_prompt"
    assert floor.dimension == ReviewDimension.PROMPT_ALIGNMENT

    projected = project_finding_to_violation(
        normalize_finding(
            {
                "code": "PROMPT_SOURCE_ACTION_LOST",
                "message": "动作丢失",
                "severity": "blocking",
                "target_refs": ["frag_003"],
                "expected": "补回动作",
            }
        )
    )
    assert projected.issue_code == "PROMPT_SOURCE_ACTION_LOST"
    assert projected.issue_type == IssueType.PROMPT
    assert projected.fragment_id == "frag_003"
    assert projected.source_node == PipelineNode.CONVERT_PROMPT
    assert projected.severity.value == "critical"

    from_violation = finding_from_violation(
        BasicViolation.create(
            "PROMPT_EMPTY",
            IssueType.PROMPT,
            "提示词为空",
            fragment_id="frag_009",
        )
    )
    assert from_violation.code == "PROMPT_EMPTY"
    assert from_violation.target_refs == ["frag_009"]
    assert from_violation.fingerprint == derive_fingerprint(
        "PROMPT_EMPTY", ["frag_009"]
    )


def test_normalize_semantic_result_downgrades_low_confidence_and_merge_consensus():
    result = normalize_semantic_result(
        {
            "provider": "reviewer-a",
            "findings": [
                {
                    "code": "SCRIPT_EVENT_NOT_COVERED",
                    "severity": "blocking",
                    "message": "事件未覆盖",
                    "target_refs": ["shot_001"],
                    "confidence": 0.4,
                },
                {
                    "code": "not_registered",
                    "severity": "blocking",
                    "message": "未知码",
                    "target_refs": ["shot_001"],
                    "confidence": 0.95,
                },
            ],
        }
    )
    assert result.findings[0].severity == ReviewSeverity.WARNING
    assert result.findings[1].code == "UNCLASSIFIED"
    assert result.findings[1].finding_id == "reviewer-a:1"

    blocking_a = normalize_semantic_result(
        {
            "provider": "a",
            "findings": [
                {
                    "code": "SCRIPT_EVENT_NOT_COVERED",
                    "severity": "blocking",
                    "message": "版本 A",
                    "target_refs": ["shot_001"],
                    "confidence": 0.9,
                }
            ],
        }
    )
    blocking_b = normalize_semantic_result(
        {
            "provider": "b",
            "findings": [
                {
                    "code": "SCRIPT_EVENT_NOT_COVERED",
                    "severity": "blocking",
                    "message": "版本 B",
                    "target_refs": ["shot_001"],
                    "confidence": 0.9,
                }
            ],
        }
    )
    consensus = merge_semantic_reviews([blocking_a, blocking_b])
    assert consensus.findings[0].severity == ReviewSeverity.BLOCKING
    assert consensus.findings[0].evidence["blocking_votes"] == 2

    single = merge_semantic_reviews([blocking_a])
    assert single.findings[0].severity == ReviewSeverity.WARNING


def _fragment(prompt: str = "男子站在窗边") -> AIVideoPrompt:
    return AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=3.0)


def _source_context() -> dict:
    return {
        "elements": {
            "elem_001": {
                "type": "action",
                "character": "周宁",
                "content": "周宁把信封塞进大衣内袋，站在窗边等待。",
            }
        },
        "scenes": ["scene_001"],
        "fragments": {"frag_001": {"element_ids": ["elem_001"]}},
        "character_anchors": {"周宁": "clothing=深色大衣"},
        "style_constraints": ["style: cinematic"],
    }


def test_llm_audit_prompt_contains_source_context_and_stage_catalog():
    auditor = LLMQualityAuditor(None, ShotConfig(enable_llm=False))

    prompt = auditor._build_audit_prompt(
        AIVideoInstructions(fragments=[_fragment()]), _source_context()
    )

    assert "把信封塞进大衣内袋" in prompt
    assert "PROMPT_SOURCE_ACTION_LOST" in prompt
    assert "frag_001" in prompt


def test_llm_normalization_keeps_verbatim_findings_and_drops_invalid_ones():
    auditor = LLMQualityAuditor(None, ShotConfig(enable_llm=False))
    fragments_data = [
        {
            "id": "frag_001",
            "duration": 3.0,
            "prompt": "男子站在窗边，气氛紧张",
        }
    ]

    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "issues": [
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "severity": "INFO",
                    "message": "动作锚点丢失",
                    "target_refs": ["frag_001"],
                    "source_refs": ["elem_001"],
                    "evidence": {
                        "target_excerpt": "男子站在窗边",
                        "source_excerpt": "把信封塞进大衣内袋",
                    },
                    "expected": "写出把信封塞进大衣内袋的动作",
                    "finding_id": "llm-supplied",
                    "fingerprint": "llm-fake",
                    "stage": "parse_script",
                    "dimension": "fidelity",
                },
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "severity": "WARNING",
                    "message": "证据编造",
                    "target_refs": ["frag_001"],
                    "source_refs": ["elem_001"],
                    "evidence": {"target_excerpt": "不存在的原文"},
                    "expected": "补回动作",
                },
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "severity": "WARNING",
                    "message": "源引用伪造",
                    "target_refs": ["frag_001"],
                    "source_refs": ["elem_999"],
                    "expected": "补回动作",
                },
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "severity": "WARNING",
                    "message": "semantic 缺少 expected",
                    "target_refs": ["frag_001"],
                },
                {
                    "code": "made_up_code",
                    "severity": "INFO",
                    "message": "乱码进入人工",
                    "target_refs": ["frag_001"],
                },
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "target_refs": ["frag_404"],
                    "expected": "目标不存在",
                },
            ],
        },
        fragments_data,
        source_context=_source_context(),
    )

    codes = [issue["code"] for issue in normalized["issues"]]
    assert codes == ["PROMPT_SOURCE_ACTION_LOST", "UNCLASSIFIED"]
    kept = normalized["issues"][0]
    assert kept["finding_id"] == "llm:1"
    assert kept["stage"] == "convert_prompt"
    assert kept["dimension"] == "prompt_alignment"
    assert kept["severity"] == "warning"
    assert kept["fingerprint"] == derive_fingerprint(
        "PROMPT_SOURCE_ACTION_LOST", ["frag_001"]
    )

    stats = normalized["normalization"]
    assert stats["unclassified"] == 1
    assert [item["reason"] for item in stats["dropped"]] == [
        "evidence_not_verbatim",
        "invalid_source_refs",
        "missing_expected",
        "unresolved_target_refs",
    ]
    assert all(issue["code"] for issue in normalized["issues"])


def test_llm_audit_report_projects_findings_and_records_normalization():
    auditor = LLMQualityAuditor(None, ShotConfig(enable_llm=False))
    instructions = AIVideoInstructions(fragments=[_fragment()])
    fragments_data = [{"id": "frag_001", "duration": 3.0, "prompt": "男子站在窗边"}]
    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "quality_score": 82,
            "issues": [
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "severity": "WARNING",
                    "message": "缺少具体动作",
                    "target_refs": ["frag_001"],
                    "source_refs": ["elem_001"],
                    "evidence": {
                        "target_excerpt": "男子站在窗边",
                        "source_excerpt": "把信封塞进大衣内袋",
                    },
                    "expected": "写出把信封塞进大衣内袋的动作",
                },
                {
                    "code": "bogus",
                    "severity": "WARNING",
                    "message": "未知问题",
                    "target_refs": ["frag_001"],
                },
            ],
        },
        fragments_data,
        source_context=_source_context(),
    )

    report = auditor._convert_to_report(normalized, instructions)

    assert [v.issue_code for v in report.violations] == [
        "PROMPT_SOURCE_ACTION_LOST",
        "UNCLASSIFIED",
    ]
    assert report.violations[0].issue_type == IssueType.PROMPT
    assert report.violations[0].fragment_id == "frag_001"
    assert report.violations[0].source_node == PipelineNode.CONVERT_PROMPT
    assert report.metadata["finding_normalization"]["unclassified"] == 1
    assert len(report.metadata["llm_findings"]) == 2


def test_repair_params_never_contain_empty_or_lowercase_codes():
    params = QualityRepairParams(fix_needed=True)
    params.add_issue_code("prompt_empty")
    params.add_issue_code("")
    params.add_issue_code("  ")
    assert params.issue_codes == ["PROMPT_EMPTY"]

    agent = QualityAuditorAgent(None, None)
    violation = BasicViolation.create(
        "prompt_empty",
        IssueType.PROMPT,
        "提示词为空",
        fragment_id="frag_001",
        source_node=PipelineNode.CONVERT_PROMPT,
    )
    report = QualityAuditReport(violations=[violation])
    enhanced = agent._enhance_report(
        report,
        AIVideoInstructions(fragments=[_fragment()]),
        {},
    )
    repair = enhanced.repair_params[PipelineNode.CONVERT_PROMPT]
    assert repair.issue_codes == ["PROMPT_EMPTY"]
    assert all(code.strip() for code in repair.issue_codes)

    codeless = BasicViolation(
        issue_type=IssueType.OTHER,
        issue_desc="阶段问题没有携带问题码",
        source_node=PipelineNode.CONVERT_PROMPT,
    )
    merged = agent._merge_reports_with_dedup(
        QualityAuditReport(violations=[]),
        None,
        AIVideoInstructions(fragments=[_fragment()]),
        {PipelineNode.CONVERT_PROMPT: [codeless]},
    )
    assert [item.issue_code for item in merged.violations] == ["UNCLASSIFIED"]


@pytest.mark.parametrize(
    ("code", "expected_dimension"),
    [
        ("PROMPT_SOURCE_ACTION_LOST", ReviewDimension.PROMPT_ALIGNMENT),
        ("SCRIPT_EVENT_NOT_COVERED", ReviewDimension.FIDELITY),
        ("APPEARANCE_CHANGE", ReviewDimension.CONTINUITY),
        ("SCRIPT_DIALOGUE_LOSS", ReviewDimension.COMPLETENESS),
    ],
)
def test_spec_dimension_matches_catalog_contract(code, expected_dimension):
    assert spec_for_code(code).dimension == expected_dimension


def test_llm_audit_evidence_accepts_audio_cue_excerpt():
    """LLM 引用音频提示/对白 cue 作为证据时应通过逐字校验。"""
    auditor = LLMQualityAuditor(None, ShotConfig(enable_llm=False))
    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "quality_score": 82,
            "issues": [
                {
                    "code": "PROMPT_DIALOGUE_CUE_MISMATCH",
                    "severity": "WARNING",
                    "message": "对白划分与源对白不一致",
                    "target_refs": ["frag_001"],
                    "evidence": {
                        "target_excerpt": "来不来？就像高二你教我物理那样。",
                        "source_excerpt": "缺个记分员",
                    },
                    "expected": "片段对白 cue 与源对白一致",
                }
            ],
        },
        [
            {
                "id": "frag_001",
                "prompt": "中景镜头，张晨站在走廊",
                "audio_prompt": "young male voice, clear dialogue",
                "dialogue_cues": ["来不来？就像高二你教我物理那样。"],
            }
        ],
        source_context={
            "elements": {
                "elem_001": {"content": "篮球赛缺个记分员，你字最好"},
            }
        },
    )

    assert [issue["code"] for issue in normalized["issues"]] == [
        "PROMPT_DIALOGUE_CUE_MISMATCH"
    ]
    assert normalized["issues"][0]["evidence"]["target_excerpt"] == (
        "来不来？就像高二你教我物理那样。"
    )
    assert normalized["normalization"]["dropped"] == []
