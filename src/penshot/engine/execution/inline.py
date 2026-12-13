from collections.abc import Callable
from typing import TypeVar

from penshot.core.domain.planning import PlanningRequest

T = TypeVar("T")


class InlineExecutionAdapter:
    def execute(
        self,
        request: PlanningRequest,
        operation: Callable[[PlanningRequest], T],
    ) -> T:
        return operation(request)
