from penshot.engine.execution import CreateShotPlan, Stage, run_stages
from penshot.engine.execution import InlineExecutionAdapter
from penshot.core.domain import PlanningPolicy, PlanningRequest


def test_planning_policy_rejects_invalid_duration_range():
    try:
        PlanningPolicy(min_fragment_duration=6, max_fragment_duration=5)
    except ValueError as exc:
        assert "不能小于" in str(exc)
    else:
        raise AssertionError("expected invalid duration range to fail")


def test_stage_runner_runs_in_order_and_reports_progress():
    progress = []
    result = run_stages(
        1,
        (
            Stage("double", lambda value: value * 2),
            Stage("increment", lambda value: value + 1),
        ),
        on_progress=lambda name, current, total: progress.append(
            (name, current, total)
        ),
    )

    assert result == 3
    assert progress == [("double", 1, 2), ("increment", 2, 2)]


def test_inline_executor_calls_operation_with_request():
    request = PlanningRequest(script="短剧本")
    executor = InlineExecutionAdapter()

    assert executor.execute(request, lambda value: value.script) == "短剧本"


def test_create_shot_plan_validates_engine_output(monkeypatch):
    request = PlanningRequest(script="短剧本")
    expected = object()
    validated = []

    class Engine:
        def plan(self, value):
            assert value is request
            return expected

    def validate(value):
        validated.append(value)

    monkeypatch.setattr("penshot.core.validation.require_valid_film_plan", validate)

    result = CreateShotPlan(Engine(), InlineExecutionAdapter()).execute(request)

    assert result is expected
    assert validated == [expected]
