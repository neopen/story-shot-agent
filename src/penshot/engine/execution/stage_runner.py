from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")
ProgressCallback = Callable[[str, int, int], None]


@dataclass(frozen=True)
class Stage(Generic[T]):
    name: str
    run: Callable[[T], T]


def run_stages(
    value: T,
    stages: tuple[Stage[T], ...],
    on_progress: ProgressCallback | None = None,
) -> T:
    total = len(stages)
    for index, stage in enumerate(stages, start=1):
        value = stage.run(value)
        if on_progress is not None:
            on_progress(stage.name, index, total)
    return value
