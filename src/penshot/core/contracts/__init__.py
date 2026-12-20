"""PenShot 共享契约模型与校验入口。"""

# ruff: noqa: F401 - 非冻结辅助符号仍保留顶层可导入，不列入 __all__ 稳定面

from typing import Any

from penshot.core.contracts.errors import (
    build_contract_error,
    error_from_exception,
    error_from_http_status,
    error_from_task_message,
)
from penshot.core.contracts.penshot import (
    AGENT_DEFINITION_SCHEMA,
    AGENT_RESULT_SCHEMA,
    CAPABILITY_ADVERTISEMENT_SCHEMA,
    COMMUNITY_BUSINESS_CAPABILITIES,
    ERROR_SCHEMA,
    EXECUTION_RESULT_SCHEMA,
    HUMAN_INTERACTION_SCHEMA,
    HUMAN_INTERACTION_SUBMISSION_SCHEMA,
    PENSHOT_AGENT_ID,
    PENSHOT_AGENT_VERSION,
    PENSHOT_PROVIDER,
    PENSHOT_TASK_INPUT_CONTRACT_ID,
    PENSHOT_TASK_INPUT_SCHEMA,
    PENSHOT_TASK_OUTPUT_CONTRACT_ID,
    PENSHOT_TASK_OUTPUT_SCHEMA,
    PENSHOT_TASK_TYPES,
    PROFESSIONAL_BUSINESS_CAPABILITIES,
    build_agent_definition,
    build_agent_result,
    build_capability_advertisement,
    build_error,
    build_execution_result,
    build_human_interaction,
    build_human_interaction_submission,
    build_penshot_execution_bundle,
    build_penshot_task_input,
    business_capabilities,
    require_valid_penshot_task_input,
    require_valid_penshot_task_output,
    validate_penshot_task_input,
    validate_penshot_task_output,
)
from penshot.core.contracts.shared._source import (
    CONTRACT_COMMIT,
    CONTRACT_REPOSITORY_VERSION,
)
from penshot.core.contracts.shared.generated import (
    AudioPlan,
    Character,
    Continuity,
    FilmPlan,
    Fragment,
    ModelRoutePlan,
    Prompt,
    Provenance,
    Provenance1,
    QualityReport,
    ResourceReference,
    Scene,
    Script,
    Shot,
    StoryAnalysis,
    Storyboard,
    StyleProfile,
)
from penshot.core.contracts.shared.registry import (
    CHARACTER_SCHEMA,
    FILM_PLAN_SCHEMA,
    FRAGMENT_SCHEMA,
    PROMPT_SCHEMA,
    SCENE_SCHEMA,
    SCHEMA_ROOT,
    SCRIPT_SCHEMA,
    SHOT_SCHEMA,
    STORYBOARD_SCHEMA,
    load_schema,
    schema_registry,
    validator_for,
)

FragmentProvenance = Provenance1

_VALIDATION_NAMES = {
    "ContractValidationError",
    "require_valid_contract",
    "require_valid_film_plan",
    "validate_character",
    "validate_contract",
    "validate_film_plan",
    "validate_fragment",
    "validate_prompt",
    "validate_scene",
    "validate_script",
    "validate_shot",
    "validate_storyboard",
}

__all__ = [
    "CHARACTER_SCHEMA",
    "CONTRACT_COMMIT",
    "CONTRACT_REPOSITORY_VERSION",
    "FILM_PLAN_SCHEMA",
    "FRAGMENT_SCHEMA",
    "PROMPT_SCHEMA",
    "SCENE_SCHEMA",
    "SCHEMA_ROOT",
    "SCRIPT_SCHEMA",
    "SHOT_SCHEMA",
    "STORYBOARD_SCHEMA",
    "AudioPlan",
    "Character",
    "Continuity",
    "ContractValidationError",
    "FilmPlan",
    "Fragment",
    "FragmentProvenance",
    "ModelRoutePlan",
    "Prompt",
    "Provenance",
    "Provenance1",
    "QualityReport",
    "ResourceReference",
    "Scene",
    "Script",
    "Shot",
    "StoryAnalysis",
    "Storyboard",
    "StyleProfile",
    "load_schema",
    "require_valid_contract",
    "require_valid_film_plan",
    "schema_registry",
    "validate_character",
    "validate_contract",
    "validate_film_plan",
    "validate_fragment",
    "validate_prompt",
    "validate_scene",
    "validate_script",
    "validate_shot",
    "validate_storyboard",
    "validator_for",
]


def __getattr__(name: str) -> Any:
    """按需加载校验入口，避免契约包与校验包循环导入。"""
    if name not in _VALIDATION_NAMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from penshot.core import validation

    value = getattr(validation, name)
    globals()[name] = value
    return value
