"""执行用例与执行适配。"""

from penshot.engine.execution.create_shot_plan import CreateShotPlan
from penshot.engine.execution.inline import InlineExecutionAdapter
from penshot.engine.execution.stage_runner import Stage, run_stages

__all__ = ["CreateShotPlan", "InlineExecutionAdapter", "Stage", "run_stages"]
