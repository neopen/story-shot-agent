from typing import TYPE_CHECKING, Protocol

from penshot.domain.planning import PlanningRequest

if TYPE_CHECKING:
    from penshot.contracts.generated import FilmPlan


class PlanningEngine(Protocol):
    def plan(self, request: PlanningRequest) -> "FilmPlan": ...
