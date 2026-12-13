"""Pro 核心概念字段契约测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from penshot.core.contracts import FilmPlan
from penshot.core.domain.pro_context import (
    PRO_NAMESPACE,
    InputRevisionRef,
    ProPlanContext,
    ProjectRef,
    SessionRef,
    attach_pro_context,
    read_pro_context,
)
from penshot.core.validation import ContractValidationError, require_valid_film_plan
from penshot.plugins import (
    FilmPlanEnhancer,
    Plugin,
    PluginConfigurationError,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def plan() -> FilmPlan:
    """读取共享契约官方示例作为有效计划基线。"""
    data = json.loads(
        (ROOT / "tests" / "fixtures" / "contracts" / "film-plan.json").read_text(
            encoding="utf-8"
        )
    )
    return FilmPlan.model_validate(data)


def _context(with_revision: bool = True) -> ProPlanContext:
    """构造指向同一项目与会话的 Pro 上下文。"""
    return ProPlanContext(
        project=ProjectRef(project_id="proj_1"),
        session=SessionRef(project_id="proj_1", session_id="sess_1"),
        input_revision=(
            InputRevisionRef(
                revision_id="rev_2",
                project_id="proj_1",
                session_id="sess_1",
                revision_number=2,
                input_type="script",
                change_intent="SUPPLEMENT",
                source_id="src_1",
                parent_revision_id="rev_1",
                metadata={"note": "补充第二幕"},
            )
            if with_revision
            else None
        ),
    )


def test_attach_and_read_pro_context(plan: FilmPlan) -> None:
    """Pro 上下文只写入 penshot.pro 命名空间，且可往返读取。"""
    context = _context()

    attached = attach_pro_context(plan, context)

    payload = attached.extensions[PRO_NAMESPACE]
    assert payload["contract_version"] == "1.0"
    assert payload["project"] == {"project_id": "proj_1"}
    assert payload["input_revision"]["change_intent"] == "SUPPLEMENT"
    assert PRO_NAMESPACE not in plan.extensions
    assert read_pro_context(attached) == context
    require_valid_film_plan(attached)


def test_pro_context_allows_missing_revision(plan: FilmPlan) -> None:
    """仅引用项目与会话时 input_revision 可以省略。"""
    attached = attach_pro_context(plan, _context(with_revision=False))

    assert "input_revision" not in attached.extensions[PRO_NAMESPACE]
    assert read_pro_context(attached).input_revision is None  # type: ignore[union-attr]
    require_valid_film_plan(attached)


def test_cross_project_references_are_rejected() -> None:
    """嵌套引用必须指向同一项目与会话。"""
    with pytest.raises(ValidationError, match="session.project_id"):
        ProPlanContext(
            project=ProjectRef(project_id="proj_1"),
            session=SessionRef(project_id="proj_2", session_id="sess_1"),
        )


def test_unknown_pro_fields_are_rejected(plan: FilmPlan) -> None:
    """Pro 载荷不允许携带契约外字段。"""
    data = plan.model_dump(mode="json", by_alias=True)
    data["extensions"][PRO_NAMESPACE] = {
        "contract_version": "1.0",
        "project": {"project_id": "proj_1"},
        "session": {"project_id": "proj_1", "session_id": "sess_1"},
        "unknown": True,
    }
    broken = FilmPlan.model_validate(data)

    with pytest.raises(ContractValidationError, match="penshot.pro"):
        require_valid_film_plan(broken)


def test_malformed_pro_payload_fails_contract(plan: FilmPlan) -> None:
    """缺失必填引用时 FilmPlan 契约校验必须失败。"""
    data = plan.model_dump(mode="json", by_alias=True)
    data["extensions"][PRO_NAMESPACE] = {
        "contract_version": "1.0",
        "project": {"project_id": "proj_1"},
    }
    broken = FilmPlan.model_validate(data)

    with pytest.raises(ContractValidationError, match="session"):
        require_valid_film_plan(broken)


async def test_plugin_cannot_write_malformed_pro_context(plan: FilmPlan) -> None:
    """插件增强阶段同样受 Pro 字段契约约束。"""

    def enhance(candidate, context):
        candidate.extensions[PRO_NAMESPACE] = {"project": {"project_id": "proj_1"}}
        return candidate

    class _BrokenProPlugin(Plugin):
        def __init__(self) -> None:
            self.manifest = PluginManifest(
                manifest_version="1.0",
                plugin=PluginMetadata(
                    plugin_id="pro.broken",
                    plugin_version="1.0.0",
                    edition="professional",
                    capabilities=[],
                ),
                entrypoint="pro.broken:Plugin",
                permissions=["workflow.extend"],
            )

        def enhancers(self) -> tuple[FilmPlanEnhancer, ...]:
            return (FilmPlanEnhancer("after", enhance),)

    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(
        _BrokenProPlugin()
    )

    with pytest.raises(PluginConfigurationError, match="无效 FilmPlan"):
        await registry.enhance_film_plan(plan, "after")
