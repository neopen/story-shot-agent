"""同步固定版本的共享契约包，并可选重新生成 Pydantic v2 模型。"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_MODELS_ROOT = ROOT / "src" / "penshot" / "core" / "contracts" / "shared"
SCHEMA_SOURCE_PATH = ROOT / "src" / "penshot" / "core" / "schema" / "_source.py"
BUNDLE_OUTPUT = ROOT / "src" / "penshot" / "core" / "schema" / "bundle"


def _load_bundle_module() -> ModuleType:
    """独立加载 schema/bundle.py，避免导入完整 penshot 包及运行期依赖。"""
    module_path = ROOT / "src" / "penshot" / "core" / "schema" / "bundle.py"
    spec = importlib.util.spec_from_file_location("penshot_schema_bundle", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载契约包模块: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _pinned_version() -> str:
    """读取当前 _source.py 固定的契约版本。"""
    text = SCHEMA_SOURCE_PATH.read_text(encoding="utf-8")
    match = re.search(r'CONTRACT_REPOSITORY_VERSION\s*=\s*"([^"]+)"', text)
    if match is None:
        raise RuntimeError(f"无法读取契约版本: {SCHEMA_SOURCE_PATH}")
    return match.group(1)


def _archive_version(archive: Path) -> str:
    """从契约归档的发布清单中读取版本号。"""
    with zipfile.ZipFile(archive) as reader:
        for name in reader.namelist():
            if name.endswith("/publication-community.json"):
                manifest = json.loads(reader.read(name).decode("utf-8"))
                version = manifest.get("version")
                if isinstance(version, str) and version:
                    return version
    raise RuntimeError("契约归档中缺少 publication-community.json")


def _write_source_metadata(version: str, commit: str) -> None:
    """记录包内契约包的来源版本与提交。"""
    content = (
        '"""共享契约来源元数据，由 tools/sync_contracts.py 生成。"""\n\n'
        f"CONTRACT_REPOSITORY_VERSION = {json.dumps(version)}\n"
        f"CONTRACT_COMMIT = {json.dumps(commit)}\n"
    )
    SCHEMA_SOURCE_PATH.write_text(
        content,
        encoding="utf-8",
    )


def _flatten_identifier_refs(value: Any) -> Any:
    """把通用标识引用展开为字符串约束，避免 RootModel 包装。"""
    if isinstance(value, dict):
        if value.get("$ref") == "../common/identifier.schema.json":
            return {
                "type": "string",
                "minLength": 1,
                "maxLength": 256,
            }
        return {key: _flatten_identifier_refs(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_flatten_identifier_refs(item) for item in value]
    return value


def _generation_input(root: Path, schema_source: Path) -> Path:
    """准备带稳定英文模型名的临时 Schema 树。"""
    schema_root = root / "schemas"
    shutil.copytree(schema_source, schema_root)
    titles = {
        "production/film-plan.schema.json": "FilmPlan",
        "production/script.schema.json": "Script",
        "production/storyboard.schema.json": "Storyboard",
        "production/character.schema.json": "Character",
        "production/scene.schema.json": "Scene",
        "production/shot.schema.json": "Shot",
        "production/fragment.schema.json": "Fragment",
        "production/prompt.schema.json": "Prompt",
        "resource/resource-reference.schema.json": "ResourceReference",
    }
    for relative_path, title in titles.items():
        path = schema_root / relative_path
        schema = _flatten_identifier_refs(json.loads(path.read_text(encoding="utf-8")))
        schema["title"] = title
        path.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return schema_root / "production" / "film-plan.schema.json"


def _generate_models(schema_source: Path) -> None:
    """从 FilmPlan Schema 生成可重复的 Pydantic 模型。"""
    output = CONTRACT_MODELS_ROOT / "generated.py"
    if output.exists():
        output.unlink()
    with tempfile.TemporaryDirectory() as temporary:
        input_path = _generation_input(Path(temporary), schema_source)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "datamodel_code_generator",
                "--input",
                str(input_path),
                "--input-file-type",
                "jsonschema",
                "--output",
                str(output),
                "--allow-remote-refs",
                "--target-python-version",
                "3.10",
                "--use-title-as-name",
                "--enum-field-as-literal",
                "all",
                "--use-annotated",
                "--use-standard-collections",
                "--use-union-operator",
                "--use-schema-description",
                "--use-field-description",
                "--disable-timestamp",
                "--formatters",
                "ruff-format",
                "ruff-check",
            ],
            cwd=ROOT,
            check=True,
        )
        generated = output.read_text(encoding="utf-8")
        generated = generated.replace(
            "from typing_extensions import TypeAliasType",
            "from typing_extensions import TypeAliasType\n\n"
            "from ._base import FilmPlanModel, FragmentModel",
        )
        generated = generated.replace(
            "class Fragment(BaseModel):", "class Fragment(FragmentModel):"
        )
        generated = generated.replace(
            "class FilmPlan(BaseModel):", "class FilmPlan(FilmPlanModel):"
        )
        output.write_text(generated, encoding="utf-8")


def _resolve_bundle(module: ModuleType, args: argparse.Namespace) -> Any:
    """按本地目录、归档或站点来源构建已校验的契约包。"""
    if args.source is not None:
        source = args.source.expanduser().resolve()
        if not (source / "schemas").is_dir():
            raise RuntimeError(
                f"{source} 不是有效的 Community 契约发布目录（缺少 schemas/）"
            )
        return module.load_contract_bundle(
            directory=source,
            version=args.version,
        )
    if args.archive is not None:
        archive = args.archive.expanduser().resolve()
        version = args.version or _archive_version(archive)
        return module.parse_bundle_archive(version, archive.read_bytes())
    version = args.version or _pinned_version()
    return module.fetch_contract_bundle(version, base_url=args.base_url)


def main() -> None:
    """同步契约包并按需生成模型。"""
    parser = argparse.ArgumentParser(description=__doc__)
    source_group = parser.add_mutually_exclusive_group()
    source_group.add_argument(
        "--source",
        type=Path,
        default=None,
        help="Community 契约发布目录（包含 schemas/ 与 publication-community.json）",
    )
    source_group.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="Community 契约归档 zip",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="契约版本，默认从来源元数据或归档中读取",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="版本化契约站点地址",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=BUNDLE_OUTPUT,
        help="契约包输出目录",
    )
    parser.add_argument(
        "--generate-models",
        action="store_true",
        help="同步后重新生成 generated.py",
    )
    args = parser.parse_args()

    module = _load_bundle_module()
    if args.base_url is None:
        args.base_url = module.DEFAULT_BASE_URL
    bundle = _resolve_bundle(module, args)

    film_plan = bundle.get_schema("production/film-plan.schema.json")
    if film_plan["properties"]["schema"]["const"] != "penshot.film_plan":
        raise RuntimeError("共享契约 FilmPlan 标识不兼容")
    if film_plan["properties"]["schema_version"]["const"] != "1.0":
        raise RuntimeError("共享契约 FilmPlan 版本不兼容")

    manifest = bundle.get_json("publication-community.json")
    version = bundle.version
    commit = str(manifest.get("commit") or "")
    if not commit:
        raise RuntimeError("契约包 publication-community.json 缺少 commit")

    output = args.output.expanduser().resolve()
    module.write_bundle(output, bundle, keep=("PLACEHOLDER.md",))
    _write_source_metadata(version, commit)
    if args.generate_models:
        _generate_models(output / "schemas")
    print(f"已同步共享契约 {version}（commit {commit}）的契约包 -> {output}")


if __name__ == "__main__":
    main()
