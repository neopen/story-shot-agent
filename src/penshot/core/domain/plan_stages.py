"""规划流水线业务阶段词表。

业务阶段的权威定义位于领域层，供引擎与执行适配器共同引用。
任务状态、队列与存储由 NeoTask 统一管理，PenShot 只把业务阶段
映射为 NeoTask 的进度消息。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class StageInfo:
    """阶段展示信息与整体进度权重。"""

    code: str
    name: str
    weight: int = 0


class PlanStage(Enum):
    """PenShot 规划业务阶段。"""

    # 剧本解析阶段
    PARSING_START = StageInfo("parsing_start", "开始解析剧本", 0)
    PARSING_SCRIPT = StageInfo("parsing_script", "解析剧本中", 10)
    PARSING_COMPLETE = StageInfo("parsing_complete", "剧本解析完成", 15)

    # 镜头拆分阶段
    SEGMENT_START = StageInfo("segment_start", "开始拆分镜头", 15)
    SEGMENTING = StageInfo("segmenting", "拆分镜头中", 25)
    SEGMENT_COMPLETE = StageInfo("segment_complete", "镜头拆分完成", 30)

    # 视频分割阶段
    SPLIT_START = StageInfo("split_start", "开始视频分段", 30)
    SPLITTING = StageInfo("splitting", "视频分段中", 45)
    SPLIT_COMPLETE = StageInfo("split_complete", "视频分段完成", 50)

    # 提示词转换阶段
    CONVERT_START = StageInfo("convert_start", "开始转换提示词", 50)
    CONVERTING = StageInfo("converting", "转换提示词中", 65)
    CONVERT_COMPLETE = StageInfo("convert_complete", "提示词转换完成", 70)

    # 质量审查阶段
    AUDIT_START = StageInfo("audit_start", "开始质量审查", 70)
    AUDITING = StageInfo("auditing", "质量审查中", 80)
    AUDIT_COMPLETE = StageInfo("audit_complete", "质量审查完成", 85)

    # 连续性检查阶段
    CONTINUITY_START = StageInfo("continuity_start", "开始连续性检查", 85)
    CONTINUITY_CHECKING = StageInfo("continuity_checking", "连续性检查中", 92)
    CONTINUITY_COMPLETE = StageInfo("continuity_complete", "连续性检查完成", 95)

    # 输出阶段
    OUTPUT_START = StageInfo("output_start", "开始生成输出", 95)
    OUTPUT_GENERATING = StageInfo("output_generating", "生成输出中", 98)
    COMPLETE = StageInfo("complete", "处理完成", 100)

    @property
    def code(self) -> str:
        """阶段稳定代码。"""
        return self.value.code

    @property
    def name(self) -> str:
        """阶段中文名称。"""
        return self.value.name

    @property
    def weight(self) -> int:
        """阶段对应的整体进度权重。"""
        return self.value.weight

    @classmethod
    def from_code(cls, code: str) -> PlanStage | None:
        """按稳定代码查找业务阶段。"""
        for stage in cls:
            if stage.code == code:
                return stage
        return None

    def __str__(self) -> str:
        return self.name


__all__ = ["PlanStage", "StageInfo"]
