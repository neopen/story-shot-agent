import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace


def _reviewed_case(case_id="case-1"):
    return {
        "case_id": case_id,
        "script": "内景，阿明把钥匙放在桌上。",
        "expected_source_refs": ["scene-1:event-1"],
        "tags": ["prop_handoff"],
        "metadata": {
            "status": "reviewed",
            "reviewer_ids": ["reviewer-a", "reviewer-b"],
            "adjudication_note": "已完成双标和裁决。",
        },
        "annotation": {"expected_events": ["放下钥匙"]},
    }


def test_runner_persists_film_plan_quality_report_and_manifest(tmp_path, monkeypatch):
    import penshot

    cases_path = tmp_path / "cases.json"
    cases_path.write_text(
        json.dumps([_reviewed_case()], ensure_ascii=False), encoding="utf-8"
    )
    output = tmp_path / "runs"

    class FakePlan:
        def model_dump(self, **kwargs):
            return {
                "schema": "penshot.film_plan",
                "quality_report": {"verdict": "PASS", "overall_score": 91},
            }

    monkeypatch.setattr(penshot, "plan", lambda *args, **kwargs: FakePlan())
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_community_benchmark.py",
            "--cases",
            str(cases_path),
            "--output-dir",
            str(output),
            "--run-id",
            "test-run",
            "--planner",
            "native",
        ],
    )
    try:
        runpy.run_path(
            str(Path(__file__).parents[3] / "scripts" / "run_community_benchmark.py"),
            run_name="__main__",
        )
    except SystemExit as exc:
        assert exc.code == 0

    run_dir = output / "test-run"
    artifact = json.loads((run_dir / "case-1.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert artifact["execution"]["status"] == "succeeded"
    assert artifact["quality_report"]["verdict"] == "PASS"
    assert artifact["input_sha256"]
    assert manifest["formal_evaluation_eligible"] is True
    assert manifest["succeeded"] == 1


def test_runner_rejects_all_draft_dataset_without_include_draft(tmp_path, monkeypatch):
    import penshot

    cases_path = tmp_path / "cases.json"
    case = _reviewed_case()
    case["metadata"] = {"status": "draft"}
    cases_path.write_text(json.dumps([case]), encoding="utf-8")
    monkeypatch.setattr(penshot, "plan", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_community_benchmark.py",
            "--cases",
            str(cases_path),
            "--output-dir",
            str(tmp_path / "runs"),
            "--run-id",
            "draft-run",
            "--planner",
            "native",
        ],
    )
    try:
        runpy.run_path(
            str(Path(__file__).parents[3] / "scripts" / "run_community_benchmark.py"),
            run_name="__main__",
        )
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("draft dataset must be rejected")


def test_comparison_gate_detects_regression(tmp_path, monkeypatch):
    compare_ns = runpy.run_path(
        str(Path(__file__).parents[3] / "scripts" / "compare_community_benchmark.py"),
        run_name="phase_d4_compare",
    )
    compare = SimpleNamespace(main=compare_ns["main"])
    cases_path = tmp_path / "cases.json"
    cases_path.write_text(json.dumps([_reviewed_case()]), encoding="utf-8")
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    before.write_text(
        json.dumps(
            [
                {
                    "case_id": "case-1",
                    "covered_source_refs": ["scene-1:event-1"],
                    "invented_plot_facts": [],
                    "output_fact_count": 2,
                    "blocking_issues": 0,
                    "review_score": 90,
                }
            ]
        ),
        encoding="utf-8",
    )
    after.write_text(
        json.dumps(
            [
                {
                    "case_id": "case-1",
                    "covered_source_refs": [],
                    "invented_plot_facts": ["新增动作"],
                    "output_fact_count": 2,
                    "blocking_issues": 1,
                    "review_score": 70,
                }
            ]
        ),
        encoding="utf-8",
    )
    out = tmp_path / "comparison.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "compare",
            "--cases",
            str(cases_path),
            "--before",
            str(before),
            "--after",
            str(after),
            "--output",
            str(out),
        ],
    )
    assert compare.main() == 2
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["gate"]["passed"] is False
    assert report["deltas_candidate_minus_baseline"]["source_coverage"] < 0
