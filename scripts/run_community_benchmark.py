#!/usr/bin/env python3
"""对已审核短剧本执行真实 PenShot Community 规划并归档原始产物。

本脚本调用仓库公开 SDK plan()，不会伪造模型响应。LangGraph 的模型配置沿用
PenShot 当前运行时配置；Native 路径按当前实现运行规则流水线（不调用 LLM）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _git_revision() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _safe_error_message(message: str) -> str:
    """避免异常文本意外包含 API key/token。"""
    message = re.sub(
        r"(?i)(api[_-]?key|token|authorization)(\s*[:=]\s*)[^\s,;]+",
        r"\1\2[REDACTED]",
        message,
    )
    return message[:500]


def _json_dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path("tests/fixtures/evaluation/community-short-script-cases.json"),
    )
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/benchmark-runs")
    )
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--planner", choices=("native", "langgraph"), required=True)
    parser.add_argument(
        "--model", default=os.getenv("PENSHOT_BENCHMARK_MODEL", "not-recorded")
    )
    parser.add_argument("--prompt-version", default="not-recorded")
    parser.add_argument(
        "--include-draft",
        action="store_true",
        help="仅用于执行链路调试；产物不具备正式评估资格",
    )
    parser.add_argument("--fail-fast", action="store_true")
    args = parser.parse_args()

    try:
        from penshot import plan
        from penshot.core.domain.quality_loop.evaluation import EvaluationCase
    except (
        Exception
    ) as exc:  # import/configuration failure is recorded as a clear CLI error
        parser.error(
            f"PenShot 运行依赖不可用：{type(exc).__name__}: {_safe_error_message(str(exc))}"
        )

    raw_cases = json.loads(args.cases.read_text(encoding="utf-8"))
    if not isinstance(raw_cases, list):
        parser.error("cases 必须是 JSON 数组")
    cases = [EvaluationCase.model_validate(item) for item in raw_cases]
    unsafe_ids = [
        c.case_id for c in cases if not re.fullmatch(r"[A-Za-z0-9_.-]+", c.case_id)
    ]
    if unsafe_ids:
        parser.error(f"case_id 只能包含字母、数字、点、下划线和连字符：{unsafe_ids}")
    selected = (
        cases
        if args.include_draft
        else [c for c in cases if c.metadata.get("status") == "reviewed"]
    )
    if not selected:
        parser.error(
            "没有 reviewed 样本。先完成双人标注与裁决；--include-draft 仅可用于链路调试。"
        )

    run_dir = args.output_dir / re.sub(r"[^A-Za-z0-9_.-]", "_", args.run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc)
    records: list[dict[str, Any]] = []
    stop_after_failure = False
    for case in selected:
        start = time.perf_counter()
        record: dict[str, Any] = {
            "artifact_schema_version": "1.0.0",
            "case_id": case.case_id,
            "input_script": case.script,
            "input_sha256": hashlib.sha256(case.script.encode("utf-8")).hexdigest(),
            "run_metadata": {
                "run_id": args.run_id,
                "planner": args.planner,
                "model": args.model,
                "prompt_version": args.prompt_version,
                "git_revision": _git_revision(),
                "started_at": datetime.now(timezone.utc).isoformat(),
                "dataset_status": case.metadata.get("status", "draft"),
                "python_version": sys.version.split()[0],
            },
            "execution": {"status": "running"},
        }
        try:
            film_plan = plan(
                case.script,
                metadata={
                    "script_id": case.case_id,
                    "task_id": f"{args.run_id}-{case.case_id}",
                },
                pipeline=args.planner,
            )
            dumped = _json_dump(film_plan)
            record["film_plan"] = dumped
            record["quality_report"] = (
                dumped.get("quality_report") if isinstance(dumped, dict) else None
            )
            record["execution"] = {
                "status": "succeeded",
                "duration_seconds": round(time.perf_counter() - start, 4),
            }
        except Exception as exc:
            record["execution"] = {
                "status": "failed",
                "duration_seconds": round(time.perf_counter() - start, 4),
                "error_type": type(exc).__name__,
                "error_message": _safe_error_message(str(exc)),
            }
            if args.fail_fast:
                stop_after_failure = True
        path = run_dir / f"{case.case_id}.json"
        path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        records.append(record)
        if stop_after_failure:
            break

    succeeded = sum(r["execution"]["status"] == "succeeded" for r in records)
    manifest = {
        "manifest_schema_version": "1.0.0",
        "run_id": args.run_id,
        "planner": args.planner,
        "model": args.model,
        "prompt_version": args.prompt_version,
        "dataset_path": str(args.cases),
        "dataset_total_cases": len(cases),
        "selected_cases": len(selected),
        "attempted_cases": len(records),
        "reviewed_cases": sum(c.metadata.get("status") == "reviewed" for c in selected),
        "include_draft": args.include_draft,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "git_revision": _git_revision(),
        "succeeded": succeeded,
        "failed": len(records) - succeeded,
        "formal_evaluation_eligible": not args.include_draft
        and all(c.metadata.get("status") == "reviewed" for c in selected),
        "stopped_early": stop_after_failure,
        "artifacts": [f"{r['case_id']}.json" for r in records],
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "run_dir": str(run_dir),
                "selected": len(selected),
                "succeeded": succeeded,
                "failed": len(records) - succeeded,
                "formal_evaluation_eligible": manifest["formal_evaluation_eligible"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return (
        0 if succeeded == len(records) and manifest["formal_evaluation_eligible"] else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
