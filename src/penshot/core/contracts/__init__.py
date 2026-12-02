"""PenShot 共享契约模型与校验入口。"""

from typing import Any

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
from penshot.core.contracts.shared.registry import FILM_PLAN_SCHEMA, FRAGMENT_SCHEMA

FragmentProvenance = Provenance1

_VALIDATION_NAMES = {
    "ContractValidationError",
    "require_valid_film_plan",
    "validate_film_plan",
    "validate_fragment",
}

__all__ = [
    "FILM_PLAN_SCHEMA",
    "FRAGMENT_SCHEMA",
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
    "require_valid_film_plan",
    "validate_film_plan",
    "validate_fragment",
]


def __getattr__(name: str) -> Any:
    """按需加载校验入口，避免契约包与校验包循环导入。"""
    if name not in _VALIDATION_NAMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from penshot.core import validation

    value = getattr(validation, name)
    globals()[name] = value
    return value
