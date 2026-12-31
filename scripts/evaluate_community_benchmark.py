#!/usr/bin/env python3
"""运行 PenShot Community 离线短剧本基准评估。

输入 observation 是人工评审或外部评估器产物；本脚本不调用模型，也不自行判断剧情语义。
默认只纳入 metadata.status=reviewed 的样本，--include-draft 仅用于夹具完整性检查。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from penshot.core.domain.quality_loop.evaluation import (
    EvaluationCase,
    EvaluationObservation,
    summarize_evaluation,
)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path("tests/fixtures/evaluation/community-short-script-cases.json"),
    )
    parser.add_argument(
        "--observations", type=Path, required=True, help="评审观测 JSON 数组"
    )
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/community-benchmark-report.json")
    )
    parser.add_argument(
        "--include-draft",
        action="store_true",
        help="仅用于夹具/流程调试，不代表正式基准成绩",
    )
    parser.add_argument("--run-id", default="manual", help="本次运行的稳定标识")
    parser.add_argument(
        "--planner", default="unknown", help="执行路径，例如 native 或 langgraph"
    )
    parser.add_argument(
        "--model", default="not-recorded", help="模型标识；规则评估可填写 none"
    )
    parser.add_argument(
        "--prompt-version", default="not-recorded", help="提示词/规则版本"
    )
    args = parser.parse_args()

    raw_cases = _load_json(args.cases)
    raw_observations = _load_json(args.observations)
    if not isinstance(raw_cases, list) or not isinstance(raw_observations, list):
        parser.error("cases 和 observations 必须都是 JSON 数组")

    all_cases = [EvaluationCase.model_validate(item) for item in raw_cases]
    if args.include_draft:
        selected = all_cases
    else:
        selected = [
            case for case in all_cases if case.metadata.get("status") == "reviewed"
        ]
    if not selected:
        parser.error(
            "没有已人工标注的 reviewed 样本；完成标注后再运行正式基准，或使用 --include-draft 调试"
        )

    selected_ids = {case.case_id for case in selected}
    observations = [
        EvaluationObservation.model_validate(item)
        for item in raw_observations
        if item.get("case_id") in selected_ids
    ]
    # 对全量输入先校验未知 ID 与重复项，防止过滤掩盖坏数据。
    all_observations = [
        EvaluationObservation.model_validate(item) for item in raw_observations
    ]
    all_summary = summarize_evaluation(all_cases, all_observations)
    summary = summarize_evaluation(selected, observations)

    tag_summaries = {}
    for tag in sorted({tag for case in selected for tag in case.tags}):
        tag_cases = [case for case in selected if tag in case.tags]
        tag_ids = {case.case_id for case in tag_cases}
        tag_observations = [item for item in observations if item.case_id in tag_ids]
        tag_summaries[tag] = summarize_evaluation(
            tag_cases, tag_observations
        ).model_dump(mode="json")

    report = {
        "report_schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "benchmark": "penshot-community-short-script",
        "run_metadata": {
            "run_id": args.run_id,
            "planner": args.planner,
            "model": args.model,
            "prompt_version": args.prompt_version,
        },
        "dataset_path": str(args.cases),
        "dataset_case_count": len(all_cases),
        "dataset_reviewed_case_count": sum(
            c.metadata.get("status") == "reviewed" for c in all_cases
        ),
        "draft_case_count": sum(c.metadata.get("status") == "draft" for c in all_cases),
        "include_draft": args.include_draft,
        "summary": summary.model_dump(mode="json"),
        "tag_summaries": tag_summaries,
        "all_dataset_diagnostics": all_summary.model_dump(mode="json"),
        "gate": {
            "passed": (
                not args.include_draft
                and bool(selected)
                and all(case.metadata.get("status") == "reviewed" for case in selected)
                and not summary.failed_case_ids
                and not summary.missing_observation_case_ids
                and summary.invention_rate_available
            ),
            "rules": [
                "零阻断案例",
                "预期来源引用完整覆盖",
                "无新增剧情事实",
                "新增剧情率可计算",
                "无缺失观测",
            ],
        },
        "limitations": [
            "本工具只汇总评审观测，不自动判断自然语言剧情语义。",
            "draft 样本不得作为正式版本质量成绩。",
            "使用 --include-draft 时，gate.passed 恒为 false。",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "selected_cases": len(selected),
                "reviewed_cases": report["dataset_reviewed_case_count"],
                "gate_passed": report["gate"]["passed"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["gate"]["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
