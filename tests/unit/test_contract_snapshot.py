"""共享契约快照完整性测试。

始终校验快照索引与文件一致、JSON 合法、版本号匹配；
本地存在上游契约仓库时，额外校验快照内容与记录提交一致。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHARED = ROOT / "src" / "penshot" / "core" / "contracts" / "shared"
SNAPSHOTS = SHARED / "snapshots"
SCHEMA_SOURCE = ROOT / "src" / "penshot" / "core" / "schema" / "_source.py"


def _snapshot_version() -> str:
    text = SCHEMA_SOURCE.read_text(encoding="utf-8")
    match = re.search(r'CONTRACT_REPOSITORY_VERSION\s*=\s*"([^"]+)"', text)
    assert match is not None
    return match.group(1)


def test_snapshot_index_matches_files():
    """索引登记的 schema 与磁盘文件必须完全一致。"""
    snapshot_dir = SNAPSHOTS / _snapshot_version()
    index = json.loads((snapshot_dir / "index.json").read_text(encoding="utf-8"))
    expected = {path.removeprefix("schemas/") for path in index["schemas"]}
    actual = {
        path.relative_to(snapshot_dir).as_posix()
        for path in snapshot_dir.rglob("*.json")
        if path.name != "index.json"
    }

    assert actual == expected


def test_snapshot_schemas_are_valid_json():
    """快照内所有 JSON 文件必须可解析。"""
    snapshot_dir = SNAPSHOTS / _snapshot_version()
    for path in snapshot_dir.rglob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))


def test_snapshot_matches_recorded_upstream_commit():
    """本地存在上游仓库时，校验快照与记录提交一致。"""
    repo = Path(
        os.environ.get(
            "CONTRACTS_REPO_PATH",
            str(ROOT.parent / "helpenx-shared-contracts"),
        )
    )
    if not repo.exists():
        pytest.skip(f"未找到上游契约仓库: {repo}")

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "check_contract_drift.py"),
            "--repo",
            str(repo),
        ],
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    if result.returncode == 2:
        pytest.skip(output)
    assert result.returncode == 0, output
