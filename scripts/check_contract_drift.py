"""校验 vendored 共享契约快照与上游仓库是否一致。

既支持源码契约仓库，也支持仅包含发布产物的 Community 镜像仓库
（``neotems/helpenx-community-contracts``，通过 ``publication-community.json``
记录来源版本与提交）。

用法::

    python scripts/check_contract_drift.py --repo ../helpenx-community-contracts

退出码：0 一致；1 存在漂移；2 无法检查（仓库或提交不存在）。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_ROOT = REPO_ROOT / "src" / "penshot" / "core" / "contracts" / "shared"
SOURCE_FILE = SHARED_ROOT / "_source.py"


def read_source() -> tuple[str, str]:
    """读取快照记录的契约版本与上游提交。"""
    text = SOURCE_FILE.read_text(encoding="utf-8")
    version = re.search(r'CONTRACT_REPOSITORY_VERSION\s*=\s*"([^"]+)"', text)
    commit = re.search(r'CONTRACT_COMMIT\s*=\s*"([^"]+)"', text)
    if version is None or commit is None:
        raise SystemExit(f"无法从 {SOURCE_FILE} 读取快照版本")
    return version.group(1), commit.group(1)


def _normalize(data: bytes) -> bytes:
    """统一换行符，避免 Windows 检出导致的假漂移。"""
    return data.replace(b"\r\n", b"\n")


def _resolve_target_commit(
    repo: Path, version: str, commit: str
) -> tuple[str | None, str]:
    """解析用于比对的仓库提交。

    源码仓库直接使用快照记录的来源提交；Community 发布镜像仓库不含来源仓库的
    提交历史，改为校验 ``publication-community.json`` 的来源版本与提交一致后，
    使用当前检出的 HEAD 提交与快照内容进行比对。

    返回 ``(目标提交, 提示信息)``：目标提交为 ``None`` 表示无法检查；
    为空字符串表示发布元数据与快照不一致（属于漂移）。
    """
    exists = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True,
    )
    if exists.returncode == 0:
        return commit, ""

    publication = repo / "publication-community.json"
    if not publication.is_file():
        return None, f"契约仓库中不存在提交 {commit}"

    manifest = json.loads(publication.read_text(encoding="utf-8"))
    if manifest.get("version") != version or manifest.get("commit") != commit:
        return (
            "",
            "Community 契约发布元数据与快照不一致："
            f"快照 {version}@{commit}，"
            f"仓库 {manifest.get('version')}@{manifest.get('commit')}",
        )

    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    if head.returncode != 0 or not head.stdout.strip():
        return None, "无法解析 Community 契约仓库 HEAD 提交"
    return head.stdout.strip(), ""


def check(repo: Path) -> int:
    """比较快照目录与上游指定提交的内容。"""
    version, commit = read_source()
    if not repo.exists():
        print(f"跳过：契约仓库不存在 {repo}")
        return 2

    target, message = _resolve_target_commit(repo, version, commit)
    if target is None:
        print(f"跳过：{message}")
        return 2
    if target == "":
        print(f"检测到契约快照漂移：{message}")
        return 1

    snapshot_dir = SHARED_ROOT / "snapshots" / version
    index = json.loads((snapshot_dir / "index.json").read_text(encoding="utf-8"))
    schema_paths = sorted(index["schemas"])
    expected = {path.removeprefix("schemas/"): path for path in schema_paths}
    actual = {
        path.relative_to(snapshot_dir).as_posix()
        for path in snapshot_dir.rglob("*.json")
        if path.name != "index.json"
    }

    problems: list[str] = []
    for missing in sorted(set(expected) - actual):
        problems.append(f"快照缺失文件: {missing}")
    for extra in sorted(actual - set(expected)):
        problems.append(f"快照存在未登记文件: {extra}")

    for relative, upstream_path in sorted(expected.items()):
        local = snapshot_dir / relative
        if not local.exists():
            continue
        upstream = subprocess.run(
            ["git", "-C", str(repo), "show", f"{target}:{upstream_path}"],
            capture_output=True,
        )
        if upstream.returncode != 0:
            problems.append(f"上游提交中缺失文件: {upstream_path}")
            continue
        if _normalize(local.read_bytes()) != _normalize(upstream.stdout):
            problems.append(f"内容不一致: {relative}")

    if problems:
        print(f"检测到契约快照漂移（{len(problems)} 处）：")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    if target == commit:
        print(
            f"契约快照一致：版本 {version}，提交 {commit}，共 {len(expected)} 个 schema"
        )
    else:
        print(
            f"契约快照一致：版本 {version}，镜像提交 {target}，"
            f"来源提交 {commit}，共 {len(expected)} 个 schema"
        )
    return 0


def _default_repo() -> Path:
    """优先选择相邻的 Community 发布镜像仓库，其次回退源码契约仓库。"""
    for name in ("helpenx-community-contracts", "helpenx-shared-contracts"):
        candidate = REPO_ROOT.parent / name
        if candidate.exists():
            return candidate
    return REPO_ROOT.parent / "helpenx-community-contracts"


def main() -> int:
    parser = argparse.ArgumentParser(description="校验共享契约快照与上游仓库是否一致")
    parser.add_argument(
        "--repo",
        default=str(_default_repo()),
        help="上游契约仓库路径（源码仓库或 Community 发布镜像仓库）",
    )
    args = parser.parse_args()
    return check(Path(args.repo).expanduser().resolve())


if __name__ == "__main__":
    sys.exit(main())
