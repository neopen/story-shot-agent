"""剧本分镜质量闭环公共导出。"""

from .domain_repairers import (
    MissingDialogueRepairExecutor,
    MissingEventRepairExecutor,
    UnsupportedPlotRepairExecutor,
    build_default_domain_repair_registry,
)
from .gate import build_quality_gate
from .models import (
    DimensionScore,
    QualityGateReport,
    ReflectionPlan,
    ReflectionRound,
    RepairAction,
    ReviewDimension,
    ReviewSeverity,
    SemanticFinding,
    SemanticReviewResult,
)
from .orchestration import (
    HumanReviewRecord,
    RepairBudget,
    RepairLoopReport,
    build_non_conflicting_batches,
    compare_findings,
    group_findings_by_root_cause,
    order_actions_by_dependencies,
    prioritize_findings,
    run_repair_loop,
)
from .reflection import plan_reflection
from .repair_executors import (
    RepairContext,
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
    execute_repair_plan,
)
from .semantic_review import (
    SemanticReviewer,
    merge_semantic_reviews,
    normalize_semantic_result,
)

__all__ = [
    "DimensionScore",
    "HumanReviewRecord",
    "MissingDialogueRepairExecutor",
    "MissingEventRepairExecutor",
    "QualityGateReport",
    "ReflectionPlan",
    "ReflectionRound",
    "RepairAction",
    "RepairBudget",
    "RepairContext",
    "RepairExecutionResult",
    "RepairExecutorRegistry",
    "RepairLoopReport",
    "RepairStatus",
    "ReviewDimension",
    "ReviewSeverity",
    "SemanticFinding",
    "SemanticReviewResult",
    "SemanticReviewer",
    "UnsupportedPlotRepairExecutor",
    "build_default_domain_repair_registry",
    "build_non_conflicting_batches",
    "build_quality_gate",
    "compare_findings",
    "execute_repair_plan",
    "group_findings_by_root_cause",
    "merge_semantic_reviews",
    "normalize_semantic_result",
    "order_actions_by_dependencies",
    "plan_reflection",
    "prioritize_findings",
    "run_repair_loop",
]
