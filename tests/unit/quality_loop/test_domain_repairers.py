from types import SimpleNamespace

from penshot.core.domain.quality_loop.domain_repairers import (
    build_default_domain_repair_registry,
)
from penshot.core.domain.quality_loop.models import (
    RepairAction,
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.repair_executors import (
    RepairContext,
    RepairStatus,
)
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence


def _state():
    script = ParsedScript(
        metadata={"script_id": "repair-test"},
        title="夜归",
        scenes=[
            SceneInfo(
                id="scene_1",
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
    sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_1",
                scene_id="scene_1",
                description="门外走廊空镜。",
                element_ids=[],
                start_time=0,
                duration=2,
            )
        ]
    )
    return SimpleNamespace(
        domain=SimpleNamespace(parsed_script=script, shot_sequence=sequence)
    )


def _run(code, source_refs, target_refs=None, evidence=None):
    state = _state()
    finding = SemanticFinding(
        code=code,
        severity=ReviewSeverity.BLOCKING,
        message="test finding",
        source_refs=source_refs,
        target_refs=target_refs or [],
        evidence=evidence or {},
    )
    action = RepairAction(
        action_id=f"repair:{code}",
        issue_code=code,
        target_refs=source_refs + (target_refs or []),
        instruction="repair",
    )
    registry = build_default_domain_repair_registry()
    result = registry.execute(RepairContext(action, finding, state, 1))
    return state, result


def test_missing_event_executor_creates_source_grounded_shot():
    state, result = _run("SCRIPT_EVENT_NOT_COVERED", ["e_action_1"])
    assert result.status == RepairStatus.REPAIRED
    shots = state.domain.shot_sequence.shots
    repaired = next(shot for shot in shots if "e_action_1" in shot.element_ids)
    assert repaired.description == "周宁推开门，走进客厅。"
    assert result.modified_refs == ["e_action_1"]


def test_missing_dialogue_executor_restores_verbatim_dialogue_without_overwriting_visual_lead():
    state, result = _run("SCRIPT_DIALOGUE_NOT_COVERED", ["e_dialogue_1"])
    assert result.status == RepairStatus.REPAIRED
    shots = state.domain.shot_sequence.shots
    repaired = next(shot for shot in shots if "e_dialogue_1" in shot.element_ids)
    assert "你还没睡？" in repaired.description
    assert "周宁" in repaired.description
    assert result.evidence["dialogue_text_source"] == "ParsedScript"


def test_unsupported_plot_requires_explicit_safe_removal_evidence():
    state, result = _run("UNSUPPORTED_PLOT_ADDITION", [], ["shot_1"])
    assert result.status == RepairStatus.MANUAL
    assert len(state.domain.shot_sequence.shots) == 1


def test_unsupported_plot_removes_only_explicitly_authorized_shot():
    state, result = _run(
        "UNSUPPORTED_PLOT_ADDITION",
        [],
        ["shot_1"],
        {"safe_to_remove": True, "removable_shot_ids": ["shot_1"]},
    )
    assert result.status == RepairStatus.REPAIRED
    assert state.domain.shot_sequence.shots == []
    assert result.modified_refs == ["shot_1"]


def test_repair_is_idempotent_for_already_covered_event():
    state = _state()
    state.domain.shot_sequence.shots[0].element_ids = ["e_action_1"]
    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        message="already covered",
        source_refs=["e_action_1"],
        severity=ReviewSeverity.BLOCKING,
    )
    action = RepairAction(
        action_id="repair:again",
        issue_code="SCRIPT_EVENT_NOT_COVERED",
        target_refs=["e_action_1"],
        instruction="repair",
    )
    result = build_default_domain_repair_registry().execute(
        RepairContext(action, finding, state, 2)
    )
    assert result.status == RepairStatus.NO_CHANGE
    assert len(state.domain.shot_sequence.shots) == 1


def test_registry_rolls_back_mutation_when_executor_reports_out_of_scope_change():
    from penshot.core.domain.quality_loop.repair_executors import (
        RepairExecutionResult,
        RepairExecutorRegistry,
    )

    state = _state()
    finding = SemanticFinding(
        code="CUSTOM",
        message="custom",
        source_refs=["e_action_1"],
        severity=ReviewSeverity.BLOCKING,
    )
    action = RepairAction(
        action_id="custom:1",
        issue_code="CUSTOM",
        target_refs=["e_action_1"],
        instruction="custom",
    )

    def unsafe_executor(context):
        context.state.domain.shot_sequence.shots.clear()
        return RepairExecutionResult(
            action_id="custom:1",
            issue_code="CUSTOM",
            executor="unsafe",
            status=RepairStatus.REPAIRED,
            message="unsafe",
            modified_refs=["outside_ref"],
        )

    registry = RepairExecutorRegistry()
    registry.register("CUSTOM", unsafe_executor)
    result = registry.execute(RepairContext(action, finding, state, 1))
    assert result.status == RepairStatus.REJECTED
    assert len(state.domain.shot_sequence.shots) == 1


def test_missing_event_executor_uses_canonical_shot_type_for_action():
    state, result = _run("SCRIPT_EVENT_NOT_COVERED", ["e_action_1"])
    assert result.status == RepairStatus.REPAIRED
    repaired = next(
        shot
        for shot in state.domain.shot_sequence.shots
        if "e_action_1" in shot.element_ids
    )
    assert repaired.shot_type.value == "medium_shot"
