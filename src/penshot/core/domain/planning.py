from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class PlanningPolicy:
    """社区版单次规划策略。"""

    max_fragment_duration: float = 5.0
    min_fragment_duration: float = 1.0
    duration_split_threshold: float = 5.5
    prompt_length_min: int = 20
    prompt_length_max: int = 200
    max_total_loops: int = 20
    workflow_timeout: int = 1800
    language: str | None = None

    def __post_init__(self) -> None:
        if self.min_fragment_duration <= 0:
            raise ValueError("min_fragment_duration 必须大于 0")
        if self.max_fragment_duration < self.min_fragment_duration:
            raise ValueError("max_fragment_duration 不能小于 min_fragment_duration")
        if self.prompt_length_min < 0:
            raise ValueError("prompt_length_min 不能小于 0")
        if self.prompt_length_max < self.prompt_length_min:
            raise ValueError("prompt_length_max 不能小于 prompt_length_min")
        if self.max_total_loops < 0:
            raise ValueError("max_total_loops 不能小于 0")
        if self.workflow_timeout <= 0:
            raise ValueError("workflow_timeout 必须大于 0")


@dataclass(frozen=True)
class SceneRange:
    """按解析后的场景索引选择一个规划窗口。

    索引以整份剧本解析出的场景列表为准，不按原始文本或行号切分。
    """

    start_index: int = 0
    end_index: int | None = None
    id_prefix: str = ""
    source_digest: str = ""

    def __post_init__(self) -> None:
        if self.start_index < 0:
            raise ValueError("start_index 不能小于 0")
        if self.end_index is not None and self.end_index <= self.start_index:
            raise ValueError("end_index 必须大于 start_index")
        if len(self.id_prefix) > 16:
            raise ValueError("id_prefix 长度不能超过 16")
        if any(char.isspace() for char in self.id_prefix):
            raise ValueError("id_prefix 不能包含空白字符")


@dataclass(frozen=True)
class PlanningRequest:
    """一次短剧本规划请求。"""

    script: str
    policy: PlanningPolicy = field(default_factory=PlanningPolicy)
    metadata: Mapping[str, object] = field(default_factory=dict)
    scene_range: SceneRange | None = None
    continuity_context: Mapping[str, object] | None = None
    # 下游回填的资产清单（asset_id -> asset_ref），可选
    asset_manifest: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        if not self.script or not self.script.strip():
            raise ValueError("script 不能为空")
