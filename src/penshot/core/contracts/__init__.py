"""PenShot 共享契约模型与校验入口。"""

from typing import Any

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
