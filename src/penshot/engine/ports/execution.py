from collections.abc import Callable
from typing import Protocol, TypeVar

from penshot.core.domain.planning import PlanningRequest

T = TypeVar("T")


class ExecutionPort(Protocol):
    def execute(
        self,
        request: PlanningRequest,
        operation: Callable[[PlanningRequest], T],
    ) -> T: ...
