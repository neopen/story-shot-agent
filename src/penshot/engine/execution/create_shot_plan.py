from typing import TYPE_CHECKING

from penshot.core.domain.planning import PlanningRequest
from penshot.engine.ports.execution import ExecutionPort
from penshot.engine.ports.planning import PlanningEngine

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan


class CreateShotPlan:
    def __init__(self, engine: PlanningEngine, executor: ExecutionPort) -> None:
        self._engine = engine
        self._executor = executor

    def execute(self, request: PlanningRequest) -> "FilmPlan":
        film_plan = self._executor.execute(request, self._engine.plan)

        from penshot.core.validation import require_valid_film_plan

        require_valid_film_plan(film_plan)
        return film_plan
