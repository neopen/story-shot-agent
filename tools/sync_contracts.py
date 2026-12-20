"""从 Community 契约发布目录同步 Schema 快照，并可选生成 Pydantic v2 模型。"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "src" / "penshot" / "core" / "contracts" / "shared"
SCHEMA_SOURCE_PATH = ROOT / "src" / "penshot" / "core" / "schema" / "_source.py"


def _write_source_metadata(version: str, commit: str) -> None:
    """记录包内契约快照的来源版本。"""
    content = (
        '"""共享契约快照来源，由 tools/sync_contracts.py 生成。"""\n\n'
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
    output = PACKAGE_ROOT / "generated.py"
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


def main() -> None:
    """同步 Schema 快照并按需生成模型。"""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source",
        required=True,
        type=Path,
        help="Community 契约发布目录，需包含 schemas/ 与 publication-community.json",
    )
    parser.add_argument("--generate-models", action="store_true")
    args = parser.parse_args()

    source = args.source.expanduser().resolve()
    schema_source = source / "schemas"
    publication = source / "publication-community.json"
    if not schema_source.is_dir() or not publication.is_file():
        parser.error(
            f"{source} 不是有效的 Community 契约发布目录"
            "（需包含 schemas/ 与 publication-community.json）"
        )

    manifest = json.loads(publication.read_text(encoding="utf-8"))
    film_plan = json.loads(
        (schema_source / "production" / "film-plan.schema.json").read_text(
            encoding="utf-8"
        )
    )
    if film_plan["properties"]["schema"]["const"] != "penshot.film_plan":
        raise RuntimeError("共享契约 FilmPlan 标识不兼容")
    if film_plan["properties"]["schema_version"]["const"] != "1.0":
        raise RuntimeError("共享契约 FilmPlan 版本不兼容")

    PACKAGE_ROOT.mkdir(parents=True, exist_ok=True)
    snapshot_dir = PACKAGE_ROOT / "snapshots" / manifest["version"]
    if snapshot_dir.exists():
        shutil.rmtree(snapshot_dir)
    snapshot_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(schema_source, snapshot_dir)
    _write_source_metadata(manifest["version"], manifest["commit"])
    if args.generate_models:
        _generate_models(schema_source)
    print(f"已同步共享契约 {manifest['version']} 的 Schema 快照")


if __name__ == "__main__":
    main()
