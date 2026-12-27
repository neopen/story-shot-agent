"""阶段 5 验收：规则码统一走 registry，legacy 映射与旧修复账本字段下线。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_enums import IssueType
from penshot.core.domain.quality_loop import (
    FINDING_CODES,
    SemanticFinding,
    build_default_domain_repair_registry,
    resolve_route,
)
from penshot.core.domain.quality_loop.finding_normalization import (
    STAGE_TO_PIPELINE_NODE,
)
from penshot.core.domain.quality_models import (
    AuditStatus,
    BasicViolation,
    QualityAuditReport,
    SeverityLevel,
)
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence
from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_models import PipelineNode
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import (
    DomainState,
    WorkflowState,
)

RAW_SCRIPT = "周宁推开门，走进客厅。\n周宁：你还没睡？"


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script(
        RAW_SCRIPT, script_id="SN_PHASE5", task_id="TSK_PHASE5"
    )
    state.input.user_config = ShotConfig(enable_llm=True, repair_llm_mode="auto")
    state.domain.parsed_script = ParsedScript(
        metadata={"script_id": "SN_PHASE5"},
        title="夜归",
        scenes=[
            SceneInfo(
                id="scene_001",
                location="客厅",
                elements=[
                    BaseElement(
                        id="e_action_1",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="周宁推开门，走进客厅。",
                        character="周宁",
                        duration=2.5,
                    ),
                    BaseElement(
                        id="e_dialogue_1",
                        type=ElementType.DIALOGUE,
                        sequence=2,
                        content="你还没睡？",
                        character="周宁",
                        duration=2.0,
                    ),
                ],
            )
        ],
    )
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="周宁推门走进客厅",
                start_time=0.0,
                duration=2.5,
                main_character="周宁",
                element_ids=["e_action_1"],
            ),
            ShotInfo(
                id="shot_002",
                scene_id="scene_001",
                description="周宁询问",
                start_time=2.5,
                duration=2.0,
                main_character="周宁",
                element_ids=["e_dialogue_1"],
            ),
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                element_ids=["e_action_1"],
                start_time=0.0,
                duration=2.5,
                description="推门进入",
            ),
            VideoFragment(
                id="frag_002",
                shot_id="shot_002",
                scene_id="scene_001",
                element_ids=["e_dialogue_1"],
                start_time=2.5,
                duration=2.0,
                description="对白",
            ),
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id="frag_001", prompt="短", duration=2.5),
            AIVideoPrompt(
                fragment_id="frag_002",
                prompt="客厅中景，周宁说话",
                duration=2.0,
            ),
        ]
    )
    return state


def _rule_report() -> QualityAuditReport:
    report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES,
        score=81.0,
        violations=[
            BasicViolation.create(
                "PROMPT_TOO_SHORT",
                IssueType.PROMPT,
                "提示词过短",
                severity=SeverityLevel.CRITICAL,
                fragment_id="frag_001",
                source_node=PipelineNode.CONVERT_PROMPT,
            )
        ],
    )
    report.detection_score = 81.0
    report.post_repair_score = 81.0
    return report


def _clean_report() -> QualityAuditReport:
    report = QualityAuditReport(status=AuditStatus.PASSED, score=95.0, violations=[])
    report.detection_score = 95.0
    report.post_repair_score = 95.0
    return report


def _nodes(reports, repaired_issues):
    queue = list(reports)

    def qa_process(*args, **kwargs):
        if len(queue) > 1:
            return queue.pop(0)
        return queue[0]

    def repair_result(instructions, issues, fragments):
        repaired_issues.extend(issues)
        updated = instructions.model_copy(deep=True)
        for fragment in updated.fragments:
            if not fragment.prompt.startswith("补齐的提示词"):
                fragment.prompt = "补齐的提示词：周宁推门进入客厅"
        return updated

    nodes = object.__new__(WorkflowNodes)
    nodes.llm = None
    nodes._update_task_progress = lambda *args, **kwargs: None
    nodes._complete_stage = lambda *args, **kwargs: None
    nodes.workflow_memory = SimpleNamespace(
        get_memory_list=lambda *args, **kwargs: [],
        get_memory_dict=lambda *args, **kwargs: {},
        store_short_term_memory=lambda *args, **kwargs: None,
        store_short_term_value=lambda *args, **kwargs: None,
        append_memory_value=lambda *args, **kwargs: [],
    )
    nodes.quality_auditor = SimpleNamespace(
        qa_process=qa_process,
        config=ShotConfig(enable_llm=True),
    )
    nodes.knowledge_manager = SimpleNamespace(
        count_active_templates=lambda script_id=None: 0,
        save_successful_prompt=lambda **kwargs: None,
    )
    nodes.storage = SimpleNamespace(save_obj_result=lambda *args, **kwargs: None)
    nodes.prompt_converter = SimpleNamespace(repair_result=repair_result)
    return nodes


def test_legacy_mapping_and_old_ledger_fields_are_removed():
    from penshot.core.domain.quality_loop import finding_codes, repair_state

    assert not hasattr(finding_codes, "LEGACY_STAGE_REPAIR_CODES")
    for field in (
        "fidelity_rebuild_pending",
        "fidelity_rebuild_from",
        "fidelity_reaudit_pending",
        "fidelity_stagnant_rounds",
        "quality_repair_fingerprint",
        "quality_repair_stagnant_rounds",
        "reflection_plan",
        "reflection_history",
        "reflection_round",
        "reflection_execution_results",
        "reflection_loop_report",
    ):
        assert field not in DomainState.model_fields

    unregistered = resolve_route(
        SemanticFinding(code="PROMPT_TOO_SHORT", message="提示词为空")
    )
    assert unregistered.executor_kind == "manual"
    assert unregistered.manual_reason == "no_executor"
    assert not hasattr(repair_state, "prepare_reflection_cycle")


def test_default_registry_covers_all_stage_rule_codes():
    registry = build_default_domain_repair_registry()
    stage_codes = 0
    for code, spec in FINDING_CODES.items():
        if spec.repair_kind != "rule":
            continue
        route = resolve_route(
            SemanticFinding(code=code, message="m"),
            registry=registry,
            llm_enabled=True,
        )
        if spec.stage in STAGE_TO_PIPELINE_NODE and spec.stage != "route_model":
            stage_codes += 1
            assert registry.has_executor(code), code
            assert route.executor_kind == "rule"
            assert route.executor_ref == code
        else:
            assert route.executor_kind == "manual"
    assert stage_codes >= 100


def test_quality_gate_rule_finding_runs_through_registry_and_reaudits_passed():
    state = _state()
    repaired_issues: list[BasicViolation] = []
    nodes = _nodes([_rule_report(), _clean_report()], repaired_issues)

    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    pending = repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "planned"
    assert pending["stage"] == "convert_prompt"
    action = pending["actions"][0]
    assert action["executor_kind"] == "rule"
    assert action["executor_ref"] == "PROMPT_TOO_SHORT"
    assert PipelineDecision().decide_after_audit(state) == "repair_execute"

    nodes.repair_execute_node(state)
    assert [issue.issue_code for issue in repaired_issues] == ["PROMPT_TOO_SHORT"]
    assert state.domain.instructions.fragments[0].prompt.startswith("补齐的提示词")
    pending = repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "applied"
    assert pending["applied_actions"][0]["executor_kind"] == "rule"
    entry = next(
        item
        for item in repair_state.ledger.values()
        if item.get("code") == "PROMPT_TOO_SHORT"
    )
    assert entry["executor_kind"] == "rule"
    assert entry["executor_ref"] == "PROMPT_TOO_SHORT"
    assert entry["outcome"] == "applied"
    assert PipelineDecision().decide_after_repair_execute(state) == "audit_quality"

    nodes.quality_audit_node(state)
    assert repair_state.pending_round is None
    resolved_entry = next(
        item
        for item in repair_state.ledger.values()
        if item.get("code") == "PROMPT_TOO_SHORT"
    )
    assert resolved_entry["outcome"] == "resolved"
    assert repair_state.history[-1]["outcome"] == "passed"
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "passed"
    assert state.execution.needs_human_review is False
