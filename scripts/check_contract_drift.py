"""校验构建期共享契约包与仓库固定基线（及可选上游仓库）是否一致。

默认校验 ``src/penshot/core/schema/bundle`` 中同步产物的版本、提交、索引、
SHA256SUMS 与 Schema 文件；传入 ``--repo`` 时额外与上游契约仓库比对。

用法::

    python scripts/check_contract_drift.py
    python scripts/check_contract_drift.py --repo ../helpenx-community-contracts

退出码：0 一致；1 存在漂移或契约包损坏；2 无法检查（契约包或仓库不存在）。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLE_ROOT = REPO_ROOT / "src" / "penshot" / "core" / "schema" / "bundle"
SOURCE_FILE = REPO_ROOT / "src" / "penshot" / "core" / "schema" / "_source.py"


def _load_bundle_module() -> ModuleType:
    """独立加载 schema/bundle.py，避免导入完整 penshot 包及运行期依赖。"""
    module_path = REPO_ROOT / "src" / "penshot" / "core" / "schema" / "bundle.py"
    spec = importlib.util.spec_from_file_location("penshot_schema_bundle", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载契约包模块: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def read_source() -> tuple[str, str]:
    """读取仓库固定的契约版本与上游提交。"""
    text = SOURCE_FILE.read_text(encoding="utf-8")
    version = re.search(r'CONTRACT_REPOSITORY_VERSION\s*=\s*"([^"]+)"', text)
    commit = re.search(r'CONTRACT_COMMIT\s*=\s*"([^"]+)"', text)
    if version is None or commit is None:
        raise SystemExit(f"无法从 {SOURCE_FILE} 读取契约基线元数据")
    return version.group(1), commit.group(1)


def _normalize(data: bytes) -> bytes:
    """统一换行符，避免 Windows 检出导致的假漂移。"""
    return data.replace(b"\r\n", b"\n")


def _bundle_problems(
    bundle_dir: Path, version: str, commit: str, module: ModuleType
) -> tuple[Any | None, list[str]]:
    """检查构建期契约包完整性，返回契约包与问题列表。"""
    if not bundle_dir.is_dir():
        return None, []
    try:
        bundle = module.load_contract_bundle(directory=bundle_dir, version=version)
    except Exception as exc:  # 契约包损坏或校验失败都视为漂移
        return None, [f"契约包无法加载: {exc}"]

    problems: list[str] = []
    for required in (
        "LICENSE",
        "README.md",
        "SHA256SUMS",
        "publication-community.json",
    ):
        if required not in bundle.files:
            problems.append(f"契约包缺少文件: {required}")

    if "publication-community.json" in bundle.files:
        manifest = bundle.get_json("publication-community.json")
        if not isinstance(manifest, Mapping):
            problems.append("publication-community.json 必须是 JSON 对象")
        else:
            if manifest.get("version") != version:
                problems.append(
                    f"契约包版本不一致: {manifest.get('version')!r} != {version!r}"
                )
            if manifest.get("commit") != commit:
                problems.append(
                    f"契约包提交不一致: {manifest.get('commit')!r} != {commit!r}"
                )
            if manifest.get("view") != "community":
                problems.append(
                    f"契约包视图不一致: {manifest.get('view')!r} != 'community'"
                )

    if "schemas/index.json" not in bundle.files:
        problems.append("契约包缺少 schemas/index.json")
        return bundle, problems

    index = bundle.get_json("schemas/index.json")
    schema_paths = index.get("schemas") if isinstance(index, Mapping) else None
    if not isinstance(schema_paths, list):
        problems.append("schemas/index.json 缺少 schemas 列表")
        return bundle, problems
    expected = {
        str(path).removeprefix("schemas/")
        for path in schema_paths
        if isinstance(path, str)
    }
    actual = {name.removeprefix("schemas/") for name in bundle.schema_files()}
    for missing in sorted(expected - actual):
        problems.append(f"契约包缺失 Schema: {missing}")
    for extra in sorted(actual - expected):
        problems.append(f"契约包存在未登记 Schema: {extra}")
    return bundle, problems


def _resolve_source(repo: Path, version: str, commit: str) -> tuple[str, str, str]:
    """解析上游契约比对的来源模式与目标。

    返回 ``(mode, target, message)``：

    - ``commit``：按 git 提交 ``target`` 比对（源码仓库或镜像仓库）；
    - ``worktree``：按发布目录（Release 解压产物）直接比对；
    - ``error``：发布元数据与固定基线不一致（属于漂移）；
    - ``missing``：无法检查。
    """
    is_git = (repo / ".git").exists()
    if is_git:
        exists = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{commit}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if exists.returncode == 0:
            return "commit", commit, ""

    publication = repo / "publication-community.json"
    if not publication.is_file():
        return "missing", "", f"契约仓库中不存在提交 {commit}"

    manifest = json.loads(publication.read_text(encoding="utf-8"))
    if manifest.get("version") != version or manifest.get("commit") != commit:
        return (
            "error",
            "",
            (
                "Community 契约发布元数据与固定基线不一致："
                f"基线 {version}@{commit}，"
                f"仓库 {manifest.get('version')}@{manifest.get('commit')}"
            ),
        )

    if not is_git:
        return "worktree", "", ""

    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head.returncode != 0 or not head.stdout.strip():
        return "missing", "", "无法解析 Community 契约仓库 HEAD 提交"
    return "commit", head.stdout.strip(), ""


def _compare_upstream(
    bundle: Any, repo: Path, version: str, commit: str
) -> tuple[str, str, list[str]]:
    """把契约包中的 Schema 与上游契约仓库指定版本比对。

    返回 ``(mode, detail, problems)``；``mode`` 为 ``missing`` 表示无法比对。
    """
    mode, target, message = _resolve_source(repo, version, commit)
    if mode == "missing":
        return mode, message, []
    if mode == "error":
        return mode, "", [message]
    index = bundle.get_json("schemas/index.json")
    schema_paths = sorted(str(path) for path in index["schemas"])
    expected = {path.removeprefix("schemas/"): path for path in schema_paths}
    problems: list[str] = []
    for relative, upstream_path in sorted(expected.items()):
        local = bundle.get_file(f"schemas/{relative}")
        if mode == "commit":
            upstream = subprocess.run(
                ["git", "-C", str(repo), "show", f"{target}:{upstream_path}"],
                capture_output=True,
                check=False,
            )
            if upstream.returncode != 0:
                problems.append(f"上游提交中缺失文件: {upstream_path}")
                continue
            upstream_bytes = upstream.stdout
        else:
            upstream_file = repo / upstream_path
            if not upstream_file.is_file():
                problems.append(f"上游发布目录中缺失文件: {upstream_path}")
                continue
            upstream_bytes = upstream_file.read_bytes()
        if _normalize(local) != _normalize(upstream_bytes):
            problems.append(f"内容不一致: {relative}")
    detail = f"提交 {target}" if mode == "commit" else "发布目录"
    return mode, detail, problems


def check(bundle_dir: Path, repo: Path | None = None) -> int:
    """校验构建期契约包，并在提供上游仓库时比对 Schema 内容。"""
    version, commit = read_source()
    module = _load_bundle_module()
    if not bundle_dir.exists():
        print(f"跳过：契约包目录不存在 {bundle_dir}")
        return 2

    bundle, problems = _bundle_problems(bundle_dir, version, commit, module)
    if bundle is None and not problems:
        print(f"跳过：契约包目录不存在 {bundle_dir}")
        return 2
    upstream_detail = ""
    if bundle is not None and repo is not None:
        if not repo.exists():
            print(f"跳过：契约仓库不存在 {repo}")
            return 2
        mode, upstream_detail, upstream_problems = _compare_upstream(
            bundle, repo, version, commit
        )
        if mode == "missing":
            print(f"跳过上游比对：{upstream_detail}")
            upstream_detail = ""
        else:
            problems.extend(upstream_problems)
    if problems:
        print(f"检测到契约包漂移（{len(problems)} 处）：")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    if bundle is None:
        print(f"跳过：契约包目录不存在 {bundle_dir}")
        return 2
    schema_count = len(bundle.schema_files())
    suffix = f"，已与上游契约仓库比对（{upstream_detail}）" if upstream_detail else ""
    print(
        f"契约包一致：版本 {version}，提交 {commit}，"
        f"共 {schema_count} 个 schema{suffix}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bundle",
        type=Path,
        default=BUNDLE_ROOT,
        help="构建期契约包目录（默认 src/penshot/core/schema/bundle）",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="可选上游契约仓库或发布目录，传入后额外比对 Schema 内容",
    )
    args = parser.parse_args()
    return check(
        args.bundle.expanduser().resolve(),
        args.repo.expanduser().resolve() if args.repo is not None else None,
    )


if __name__ == "__main__":
    raise SystemExit(main())
