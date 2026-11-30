"""PenShot 共享契约模型与校验入口。"""

from .generated import (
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
from .registry import FILM_PLAN_SCHEMA, FRAGMENT_SCHEMA
from .validation import (
    ContractValidationError,
    require_valid_film_plan,
    validate_film_plan,
    validate_fragment,
)

FragmentProvenance = Provenance1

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
