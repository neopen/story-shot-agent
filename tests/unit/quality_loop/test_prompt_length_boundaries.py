"""中文提示词长度统计与修复的边界测试。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.rule_quality_auditor import (
    RuleQualityAuditor,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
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
from penshot.engine.community.workflow.workflow_rule_repairers import (
    StageRuleRepairExecutor,
)
from penshot.utils.str_count_utils import count_prompt_length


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


def test_stage_rule_executor_repairs_short_chinese_prompt_with_english_message():
    agent = PromptConverterAgent(None, ShotConfig(enable_llm=False))
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt="短", duration=2.0)]
    )
    state = SimpleNamespace(
        domain=SimpleNamespace(
            instructions=instructions,
            fragment_sequence=_prompt_fragments(),
        )
    )
    executor = StageRuleRepairExecutor(
        SimpleNamespace(prompt_converter=agent),
        "convert_prompt",
    )
    finding = SemanticFinding(
        code="PROMPT_TOO_SHORT",
        message="prompt too short",
        target_refs=["frag_001"],
        severity=ReviewSeverity.WARNING,
    )
    action = RepairAction(
        action_id="rule:2",
        issue_code="PROMPT_TOO_SHORT",
        target_refs=["frag_001"],
        instruction="repair",
    )

    result = executor(RepairContext(action, finding, state, 1))

    assert result.status == RepairStatus.REPAIRED
    assert count_prompt_length(state.domain.instructions.fragments[0].prompt) >= 10


def test_prompt_length_counts_chinese_characters_in_audit_and_repair():
    auditor = RuleQualityAuditor(ShotConfig())
    clean = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="客厅中景，周宁推门进入客厅，柔和自然光",
                duration=3.0,
            )
        ]
    )
    short = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt="短", duration=3.0)]
    )

    clean_codes = {
        violation.issue_code for violation in auditor.audit(clean).violations
    }
    short_codes = {
        violation.issue_code for violation in auditor.audit(short).violations
    }

    assert "PROMPT_TOO_SHORT" not in clean_codes
    assert "PROMPT_TOO_SHORT" in short_codes


def test_prompt_length_counts_chinese_english_and_ignores_numbers_punctuation():
    assert count_prompt_length("") == 0
    assert count_prompt_length("，。！？ 123") == 0
    assert count_prompt_length("周宁 push door 2") == 4


def test_prompt_length_audit_boundaries():
    auditor = RuleQualityAuditor(ShotConfig())

    def codes(prompt: str) -> set[str]:
        instructions = AIVideoInstructions(
            fragments=[
                AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=3.0)
            ]
        )
        return {
            violation.issue_code for violation in auditor.audit(instructions).violations
        }

    assert "PROMPT_TOO_SHORT" in codes("景" * 9)
    assert "PROMPT_TOO_SHORT" not in codes("景" * 10)
    assert "PROMPT_TOO_LONG" not in codes("景" * 220)
    assert "PROMPT_TOO_LONG" in codes("景" * 221)
