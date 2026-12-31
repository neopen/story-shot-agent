#!/usr/bin/env python3
"""构建期同步固定版本的 HelpenX Shared Contracts 契约包。"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_METADATA_PATH = REPO_ROOT / "src" / "penshot" / "core" / "schema" / "_source.py"
DEFAULT_OUTPUT = REPO_ROOT / "src" / "penshot" / "core" / "schema" / "bundle"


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


def _normalize_version(version: str) -> str:
    """去除版本号首尾空白与可选 v 前缀。"""
    return str(version or "").strip().removeprefix("v")


def _source_metadata() -> tuple[str, str]:
    """读取仓库固定的共享契约版本与来源 commit。"""
    text = SOURCE_METADATA_PATH.read_text(encoding="utf-8")
    version = re.search(r'CONTRACT_REPOSITORY_VERSION\s*=\s*"([^"]+)"', text)
    commit = re.search(r'CONTRACT_COMMIT\s*=\s*"([^"]+)"', text)
    if version is None or commit is None:
        raise RuntimeError(f"无法读取契约基线元数据: {SOURCE_METADATA_PATH}")
    return version.group(1), commit.group(1)


def _matches_output(output: Path, version: str, commit: str) -> bool:
    """判断输出目录是否已包含匹配版本与提交的契约包。"""
    manifest_path = output / "publication-community.json"
    if not manifest_path.is_file() or not (output / "schemas").is_dir():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(manifest, dict):
        return False
    if _normalize_version(str(manifest.get("version") or "")) != _normalize_version(
        version
    ):
        return False
    return str(manifest.get("commit") or "") == commit


def _verify_pinned_metadata(bundle: object, version: str, commit: str) -> None:
    """校验契约包版本与来源提交符合仓库固定基线。"""
    manifest = bundle.get_json("publication-community.json")  # type: ignore[attr-defined]
    if _normalize_version(str(manifest.get("version") or "")) != version:
        raise RuntimeError(
            f"契约包版本 {manifest.get('version')!r} 与固定基线 {version!r} 不一致"
        )
    if str(manifest.get("commit") or "") != commit:
        raise RuntimeError(
            f"契约包提交 {manifest.get('commit')!r} 与固定基线 {commit!r} 不一致"
        )


def build_parser(module: ModuleType, version: str) -> argparse.ArgumentParser:
    """构建契约包同步命令行解析器。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version",
        default=version,
        help="待同步的 Shared Contracts 版本，例如 0.4.0",
    )
    parser.add_argument(
        "--base-url",
        default=module.DEFAULT_BASE_URL,
        help="版本化契约站点地址",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="接收已校验契约包的目录",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="可选本地契约归档 zip，跳过网络拉取",
    )
    parser.add_argument(
        "--if-missing",
        action="store_true",
        help="输出目录已包含匹配版本时跳过同步",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """拉取、校验并写入契约包，返回进程退出码。"""
    expected_version, expected_commit = _source_metadata()
    module = _load_bundle_module()
    args = build_parser(module, expected_version).parse_args(argv)
    version = _normalize_version(args.version)
    output = args.output.expanduser()
    if version != expected_version:
        print(
            f"[FAIL] 请求版本 {version} 与 _source.py 固定基线 "
            f"{expected_version} 不一致",
            file=sys.stderr,
        )
        return 1
    if args.archive is None and args.if_missing:
        if _matches_output(output, version, expected_commit):
            print(f"Shared Contracts v{version} 已存在 -> {output}")
            return 0
    try:
        if args.archive is not None:
            archive = args.archive.expanduser().read_bytes()
            bundle = module.parse_bundle_archive(version, archive)
        else:
            bundle = module.fetch_contract_bundle(version, base_url=args.base_url)
        _verify_pinned_metadata(bundle, version, expected_commit)
        module.write_bundle(output, bundle, keep=("PLACEHOLDER.md",))
    except Exception as exc:  # CLI 简洁报告同步失败
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print(
        f"已同步 Shared Contracts v{bundle.version}: {len(bundle.files)} 个文件 "
        f"-> {output} (sha256 {bundle.archive_sha256})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
