"""构建期共享契约包完整性测试。

校验契约包索引与 Schema 文件一致、JSON 合法、版本与固定基线一致；
本地存在上游契约仓库时，额外校验契约包内容与记录提交一致。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from penshot.core.schema._source import (
    CONTRACT_COMMIT,
    CONTRACT_REPOSITORY_VERSION,
)
from penshot.core.schema.bundle import load_contract_bundle

ROOT = Path(__file__).resolve().parents[2]


def test_bundle_index_matches_files():
    """索引登记的 Schema 与契约包内文件必须完全一致。"""
    bundle = load_contract_bundle()
    index = bundle.get_json("schemas/index.json")
    expected = {path.removeprefix("schemas/") for path in index["schemas"]}
    actual = {path.removeprefix("schemas/") for path in bundle.schema_files()}

    assert actual == expected


def test_bundle_schemas_are_valid_json():
    """契约包内所有 Schema 文件必须可解析为 JSON 对象。"""
    bundle = load_contract_bundle()
    for relative in bundle.schema_files():
        schema = bundle.get_json(relative)
        assert isinstance(schema, dict)
        assert schema.get("$id")


def test_bundle_metadata_matches_pinned_source():
    """契约包版本与提交必须与仓库固定基线一致。"""
    bundle = load_contract_bundle()
    manifest = bundle.get_json("publication-community.json")

    assert bundle.version == CONTRACT_REPOSITORY_VERSION
    assert manifest["version"] == CONTRACT_REPOSITORY_VERSION
    assert manifest["commit"] == CONTRACT_COMMIT
    assert manifest["view"] == "community"


def test_bundle_matches_recorded_upstream_commit():
    """本地存在上游仓库时，校验契约包 Schema 与记录提交一致。"""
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
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode == 2:
        pytest.skip(output)
    assert result.returncode == 0, output
