"""阶段规则修复执行器的边界测试。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
)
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
    RepairExecutorRegistry,
    RepairStatus,
)
from penshot.engine.community.workflow.workflow_rule_repairers import (
    StageRuleRepairExecutor,
)


def _state_with_prompt(prompt: str):
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=2.0)]
    )
    return SimpleNamespace(
        domain=SimpleNamespace(
            instructions=instructions,
            fragment_sequence=FragmentSequence(fragments=[]),
        )
    )


def _action(target_refs: list[str] | None = None, code: str = "PROMPT_EMPTY"):
    return RepairAction(
        action_id=f"rule:{code}",
        issue_code=code,
        target_refs=target_refs or [],
        instruction="repair",
    )


def _finding(
    code: str = "PROMPT_EMPTY",
    *,
    message: str = "",
    target_refs: list[str] | None = None,
):
    return SemanticFinding(
        code=code,
        message=message,
        target_refs=target_refs or [],
        severity=ReviewSeverity.WARNING,
    )


def test_violation_projection_handles_empty_message_and_missing_refs():
    captured = {}

    class CaptureAgent:
        def repair_result(self, instructions, issues, fragments):
            violation = issues[0]
            captured.update(
                {
                    "issue_code": violation.issue_code,
                    "issue_desc": violation.issue_desc,
                    "fragment_id": violation.fragment_id,
                }
            )
            return instructions

    state = _state_with_prompt("客厅中景，周宁推门进入客厅")
    executor = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=CaptureAgent()), "convert_prompt"
    )

    result = executor(
        RepairContext(
            _action(code="PROMPT_EMPTY"),
            _finding(code="PROMPT_EMPTY", message=""),
            state,
            1,
        )
    )

    assert result.status == RepairStatus.NO_CHANGE
    assert captured["issue_code"] == "PROMPT_EMPTY"
    assert captured["issue_desc"] == spec_for_code("PROMPT_EMPTY").description
    assert captured["fragment_id"] is None


def test_registry_downgrades_repaired_without_modified_refs_to_no_change():
    class RepairAgent:
        def repair_result(self, instructions, issues, fragments):
            instructions.fragments[0].prompt = "客厅中景，周宁推门进入客厅，柔和自然光"
            return instructions

    state = _state_with_prompt("短")
    registry = RepairExecutorRegistry()
    registry.register(
        "PROMPT_EMPTY",
        StageRuleRepairExecutor(
            SimpleNamespace(prompt_converter=RepairAgent()), "convert_prompt"
        ),
    )

    result = registry.execute(
        RepairContext(
            _action(code="PROMPT_EMPTY"),
            _finding(code="PROMPT_EMPTY", message="empty"),
            state,
            1,
        )
    )

    assert result.status == RepairStatus.NO_CHANGE
    assert result.modified_refs == []
    assert state.domain.instructions.fragments[0].prompt == "短"


def test_stage_executor_rejects_manual_required_even_if_product_changed():
    class ContradictoryAgent:
        def repair_result(self, instructions, issues, fragments):
            instructions.fragments[0].prompt = "被改写的内容"
            instructions.metadata["repair_status_history"] = [
                {"stage": "提示词转换", "status": "manual_required"}
            ]
            return instructions

    state = _state_with_prompt("短")
    executor = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=ContradictoryAgent()), "convert_prompt"
    )

    result = executor(
        RepairContext(
            _action(target_refs=["frag_001"], code="PROMPT_LOW_QUALITY"),
            _finding(
                code="PROMPT_LOW_QUALITY",
                message="提示词过于泛化",
                target_refs=["frag_001"],
            ),
            state,
            1,
        )
    )

    assert result.status == RepairStatus.MANUAL
    assert state.domain.instructions.fragments[0].prompt == "短"


def test_stage_executor_handles_none_result_and_exceptions():
    class NoneAgent:
        def repair_result(self, instructions, issues, fragments):
            instructions.metadata["repair_status_history"] = "malformed"

    class RaisingAgent:
        def repair_result(self, instructions, issues, fragments):
            raise RuntimeError("boom")

    state = _state_with_prompt("短")
    action = _action(target_refs=["frag_001"], code="PROMPT_EMPTY")
    finding = _finding(code="PROMPT_EMPTY", message="empty", target_refs=["frag_001"])

    none_result = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=NoneAgent()), "convert_prompt"
    )(RepairContext(action, finding, state, 1))
    raising_result = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=RaisingAgent()), "convert_prompt"
    )(RepairContext(action, finding, state, 1))

    assert none_result.status == RepairStatus.NO_CHANGE
    assert raising_result.status == RepairStatus.FAILED
    assert "RuntimeError: boom" in raising_result.message
