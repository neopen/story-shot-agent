"""阶段规则修复执行器的回归测试。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.script_parser.agent import ScriptParserAgent
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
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
from penshot.engine.community.workflow.workflow_rule_repairers import (
    StageRuleRepairExecutor,
    build_workflow_repair_registry,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState


def _prompt_fragments() -> FragmentSequence:
    return FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                start_time=0.0,
                duration=2.0,
                description="周宁推门进入客厅，光线柔和",
            )
        ]
    )


def test_stage_rule_executor_ignores_metadata_only_repair_history_change():
    class MetadataOnlyAgent:
        def repair_result(self, instructions, issues, fragments):
            instructions.metadata.setdefault("repair_history", []).append(
                {"issue_count": len(issues)}
            )
            return instructions

    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="客厅中景，周宁推门进入客厅，柔和自然光",
                duration=2.0,
            )
        ]
    )
    state = SimpleNamespace(
        domain=SimpleNamespace(
            instructions=instructions,
            fragment_sequence=_prompt_fragments(),
        )
    )
    executor = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=MetadataOnlyAgent()),
        "convert_prompt",
    )
    finding = SemanticFinding(
        code="PROMPT_LOW_QUALITY",
        message="提示词过于泛化",
        target_refs=["frag_001"],
        severity=ReviewSeverity.WARNING,
    )
    action = RepairAction(
        action_id="rule:1",
        issue_code="PROMPT_LOW_QUALITY",
        target_refs=["frag_001"],
        instruction="repair",
    )

    result = executor(RepairContext(action, finding, state, 1))

    assert result.status == RepairStatus.NO_CHANGE
    assert not instructions.metadata.get("repair_history")


def test_workflow_registry_falls_back_to_core_executor_for_parse_duration():
    state = WorkflowState.from_raw_script(
        "周宁推门进入客厅。", script_id="SN_RULE_FALLBACK", task_id="TSK_RULE_FALLBACK"
    )
    state.domain.parsed_script = ParsedScript(
        metadata={"script_id": "SN_RULE_FALLBACK"},
        scenes=[
            SceneInfo(
                id="scene_001",
                location="客厅",
                elements=[
                    BaseElement(
                        id="e1",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="周宁推门进入客厅",
                        duration=0.8,
                    )
                ],
            )
        ],
    )
    nodes = SimpleNamespace(
        script_parser=ScriptParserAgent(None, ShotConfig(enable_llm=False))
    )
    registry = build_workflow_repair_registry(nodes)
    finding = SemanticFinding(
        code="ELEMENT_DURATION_TOO_SHORT",
        message="element duration too short",
        target_refs=["e1"],
        severity=ReviewSeverity.WARNING,
    )
    action = RepairAction(
        action_id="rule:3",
        issue_code="ELEMENT_DURATION_TOO_SHORT",
        target_refs=["e1"],
        instruction="repair",
    )

    result = registry.execute(RepairContext(action, finding, state, 1))

    assert result.status == RepairStatus.REPAIRED
    assert result.modified_refs == ["e1"]
    assert state.domain.parsed_script.scenes[0].elements[0].duration == 2.0


def test_dialogue_missing_rule_repair_restores_dialogue_via_stage_executor():
    raw_script = "语文老师走进来，温和地说：“去走廊看看吧。”"
    state = WorkflowState.from_raw_script(
        raw_script,
        script_id="SN_DIALOGUE_REPAIR",
        task_id="TSK_DIALOGUE_REPAIR",
    )
    state.domain.parsed_script = ParsedScript(
        metadata={"script_id": "SN_DIALOGUE_REPAIR"},
        characters=[
            {"name": "语文老师", "gender": "女", "role": "配角"},
        ],
        scenes=[
            SceneInfo(
                id="scene_001",
                location="教室",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        character="语文老师",
                        content=raw_script,
                    )
                ],
            )
        ],
    )
    nodes = SimpleNamespace(
        script_parser=ScriptParserAgent(None, ShotConfig(enable_llm=False))
    )
    registry = build_workflow_repair_registry(nodes)
    finding = SemanticFinding(
        code="DIALOGUE_MISSING",
        message="对话缺失",
        target_refs=["elem_001"],
        severity=ReviewSeverity.BLOCKING,
    )
    action = RepairAction(
        action_id="rule:dialogue",
        issue_code="DIALOGUE_MISSING",
        target_refs=["elem_001"],
        instruction="恢复口头对白",
    )

    result = registry.execute(RepairContext(action, finding, state, 1))

    assert result.status == RepairStatus.REPAIRED
    elements = state.domain.parsed_script.scenes[0].elements
    assert [element.type for element in elements] == [
        ElementType.ACTION,
        ElementType.DIALOGUE,
    ]
    assert elements[1].content == "去走廊看看吧。"


def test_stage_rule_executor_maps_missing_auto_strategy_to_manual():
    class ManualAgent:
        def repair_result(self, instructions, issues, fragments):
            metadata = instructions.metadata
            metadata["repair_status_history"] = [
                {"stage": "提示词转换", "status": "manual_required"}
            ]
            return instructions

    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="客厅中景，周宁推门进入客厅，柔和自然光",
                duration=2.0,
            )
        ]
    )
    state = SimpleNamespace(
        domain=SimpleNamespace(
            instructions=instructions,
            fragment_sequence=_prompt_fragments(),
        )
    )
    executor = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=ManualAgent()),
        "convert_prompt",
    )
    finding = SemanticFinding(
        code=spec_for_code("PROMPT_LOW_QUALITY").code,
        message="提示词过于泛化",
        target_refs=["frag_001"],
        severity=ReviewSeverity.WARNING,
    )
    action = RepairAction(
        action_id="rule:4",
        issue_code="PROMPT_LOW_QUALITY",
        target_refs=["frag_001"],
        instruction="repair",
    )

    result = executor(RepairContext(action, finding, state, 1))

    assert result.status == RepairStatus.MANUAL
    assert state.domain.instructions is instructions
