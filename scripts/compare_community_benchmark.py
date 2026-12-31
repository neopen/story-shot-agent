#!/usr/bin/env python3
"""比较两个版本/执行路径的人工评审观测，生成非回退对比报告。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from penshot.core.domain.quality_loop.evaluation import (
    EvaluationCase,
    EvaluationObservation,
    summarize_evaluation,
)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--cases",
        type=Path,
        default=Path("tests/fixtures/evaluation/community-short-script-cases.json"),
    )
    p.add_argument("--before", type=Path, required=True, help="基线 observations JSON")
    p.add_argument(
        "--after", type=Path, required=True, help="候选版本 observations JSON"
    )
    p.add_argument("--before-label", default="baseline")
    p.add_argument("--after-label", default="candidate")
    p.add_argument(
        "--output", type=Path, default=Path("artifacts/benchmark-comparison.json")
    )
    a = p.parse_args()
    cases = [
        EvaluationCase.model_validate(x)
        for x in json.loads(a.cases.read_text(encoding="utf-8"))
    ]
    reviewed = [c for c in cases if c.metadata.get("status") == "reviewed"]
    if not reviewed:
        p.error("没有 reviewed 样本，禁止生成正式回归对比")
    before = [
        EvaluationObservation.model_validate(x)
        for x in json.loads(a.before.read_text(encoding="utf-8"))
    ]
    after = [
        EvaluationObservation.model_validate(x)
        for x in json.loads(a.after.read_text(encoding="utf-8"))
    ]
    b = summarize_evaluation(reviewed, before)
    c = summarize_evaluation(reviewed, after)
    deltas = {
        "source_coverage": round(c.source_coverage - b.source_coverage, 6),
        "invention_rate": round(c.invention_rate - b.invention_rate, 6),
        "blocking_case_rate": round(c.blocking_case_rate - b.blocking_case_rate, 6),
        "mean_review_score": round(c.mean_review_score - b.mean_review_score, 4),
    }
    no_regression = (
        c.source_coverage >= b.source_coverage
        and c.invention_rate <= b.invention_rate
        and c.blocking_case_rate <= b.blocking_case_rate
        and not c.failed_case_ids
        and not c.missing_observation_case_ids
        and not b.missing_observation_case_ids
        and b.invention_rate_available
        and c.invention_rate_available
    )
    report = {
        "comparison_schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {"reviewed_case_count": len(reviewed), "draft_excluded": True},
        "baseline": {"label": a.before_label, **b.model_dump(mode="json")},
        "candidate": {"label": a.after_label, **c.model_dump(mode="json")},
        "deltas_candidate_minus_baseline": deltas,
        "gate": {
            "passed": no_regression,
            "rules": [
                "source_coverage 不下降",
                "invention_rate 不上升",
                "blocking_case_rate 不上升",
                "候选版本无失败案例",
                "基线与候选版本全部 reviewed 样本均有观测",
                "两组新增剧情率均可计算",
            ],
        },
        "limitations": [
            "对比基于外部/人工提供的 observations；工具不推断剧情语义。",
            "同一数据集、同一标注版本、相同评审口径是可比性的前提。",
        ],
    }
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {"output": str(a.output), "gate_passed": no_regression, "deltas": deltas},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if no_regression else 2


if __name__ == "__main__":
    raise SystemExit(main())
