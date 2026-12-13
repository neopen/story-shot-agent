from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan


class FilmPlanRepository(Protocol):
    def save(self, plan_id: str, plan: "FilmPlan") -> None: ...

    def load(self, plan_id: str) -> "FilmPlan | None": ...
