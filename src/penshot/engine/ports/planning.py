from typing import TYPE_CHECKING, Protocol

from penshot.core.domain.planning import PlanningRequest

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan


class PlanningEngine(Protocol):
    def plan(self, request: PlanningRequest) -> "FilmPlan": ...
