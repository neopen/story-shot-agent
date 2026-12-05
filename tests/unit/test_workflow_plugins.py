"""插件增强在工作流输入、检查点和输出阶段的一致性测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from penshot.adapters.neotask.factory import TaskFactory
from penshot.config.shot_config import ShotConfig
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_plugin_host import apply_before_workflow
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.harness.lifecycle.task_lifecycle_service import TaskLifecycleService
from penshot.harness.lifecycle.task_repository import TaskRepository
from penshot.harness.lifecycle.workflow_registry import WorkflowRegistry
from penshot.plugins import (
    FilmPlanEnhancer,
    Plugin,
    PluginError,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
)
from penshot.sdk.client import create_penshot_agent


class _Plugin(Plugin):
    """测试用 FilmPlan 增强插件。"""

    def __init__(self, plugin_id: str, handler) -> None:
        self.manifest = PluginManifest(
            manifest_version="1.0",
            plugin=PluginMetadata(
                plugin_id=plugin_id,
                plugin_version="1.0.0",
                edition="professional",
                capabilities=[],
            ),
            entrypoint=f"{plugin_id}:Plugin",
            permissions=["workflow.extend"],
        )
        self._handler = handler

    def enhancers(self):
        """返回调用前增强钩子。"""
        return (FilmPlanEnhancer("before", self._handler),)


def _before_registry(handler) -> PluginRegistry:
    """创建已授权的工作流增强注册器。"""
    return PluginRegistry(granted_permissions={"workflow.extend"}).register(
        _Plugin("example.before", handler)
    )


def _output_nodes(registry: PluginRegistry | None, reports: list):
    """构造仅覆盖输出节点外部依赖的轻量节点集合。"""
    nodes = object.__new__(WorkflowNodes)
    nodes.plugin_registry = registry
    nodes._update_task_progress = lambda *args, **kwargs: None
    nodes._complete_stage = lambda *args, **kwargs: None
    nodes.output_writer = SimpleNamespace(
        save_all_reports=lambda state: reports.append(state.snapshot())
    )
    nodes._memory = SimpleNamespace(clear_script=lambda *args, **kwargs: None)
    for name in (
        "script_parser",
        "shot_segmenter",
        "video_splitter",
        "prompt_converter",
    ):
        setattr(
            nodes,
            name,
            SimpleNamespace(clear_all_state=lambda: None),
        )
    return nodes


async def test_before_enhancer_updates_new_workflow_input() -> None:
    """调用前增强改写剧本时，旧解析入口必须消费同一规范内容。"""

    def enhance(plan, context):
        plan.script.content = "专业版扩写后的剧本"
        plan.script.title = "专业版标题"
        return plan

    state = WorkflowState.from_raw_script(
        "原始剧本", script_id="SN_PLUGIN", task_id="TSK_PLUGIN"
    )
    registry = _before_registry(enhance)

    await apply_before_workflow(registry, state, None, None, False)

    assert state.input.raw_script == "专业版扩写后的剧本"
    assert state.domain.film_plan.script.content == state.input.raw_script
    assert state.domain.film_plan.script.title == "专业版标题"
    assert state.domain.film_plan.revision == 2


async def test_before_enhancer_resume_reads_and_updates_real_checkpoint() -> None:
    """续跑增强必须读写实际检查点，并让后续节点看到增强后的剧本。"""

    def enhance(plan, context):
        plan.script.content = "检查点增强剧本"
        return plan

    def first(state: WorkflowState) -> WorkflowState:
        state.domain.fix_summary["first"] = True
        return state

    def second(state: WorkflowState) -> WorkflowState:
        state.domain.fix_summary["seen_content"] = state.input.raw_script
        return state

    builder = StateGraph(WorkflowState)
    builder.add_node("first", first)
    builder.add_node("second", second)
    builder.add_edge(START, "first")
    builder.add_edge("first", "second")
    builder.add_edge("second", END)
    graph = builder.compile(checkpointer=MemorySaver(), interrupt_before=["second"])
    config = {"configurable": {"thread_id": "plugin-resume"}}
    state = WorkflowState.from_raw_script(
        "原始剧本", script_id="SN_RESUME", task_id="TSK_RESUME"
    )
    graph.invoke(state, config=config)
    assert graph.get_state(config).next == ("second",)

    await apply_before_workflow(_before_registry(enhance), state, graph, config, True)

    checkpoint = WorkflowState.model_validate(graph.get_state(config).values)
    assert checkpoint.input.raw_script == "检查点增强剧本"
    assert checkpoint.domain.film_plan.script.content == "检查点增强剧本"
    final_state = graph.invoke(None, config=config)
    assert final_state["domain"].fix_summary["seen_content"] == "检查点增强剧本"


def test_after_enhancer_refreshes_output_and_report_snapshot() -> None:
    """后置增强后的 FilmPlan、DTO 输出与报告快照必须共享同一修订。"""

    def enhance(plan, context):
        plan.script.content = "输出阶段增强剧本"
        plan.script.title = "输出阶段增强标题"
        return plan

    class AfterPlugin(Plugin):
        manifest = PluginManifest(
            manifest_version="1.0",
            plugin=PluginMetadata(
                plugin_id="example.after",
                plugin_version="1.0.0",
                edition="professional",
                capabilities=[],
            ),
            entrypoint="example.after:Plugin",
            permissions=["workflow.extend"],
        )

        def enhancers(self):
            return (FilmPlanEnhancer("after", enhance),)

    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(
        AfterPlugin()
    )
    reports: list[WorkflowState] = []
    nodes = _output_nodes(registry, reports)
    state = WorkflowState.from_raw_script(
        "原始剧本", script_id="SN_AFTER", task_id="TSK_AFTER"
    )

    nodes.generate_output_node(state)

    output = state.output.final_output
    assert output["film_plan"]["script"]["title"] == "输出阶段增强标题"
    assert output["film_plan"]["script"]["content"] == "输出阶段增强剧本"
    assert output["metadata"]["film_plan_revision"] == 2
    assert state.input.raw_script == "输出阶段增强剧本"
    assert len(reports) == 1
    assert reports[0].domain.film_plan.revision == 2
    assert reports[0].domain.film_plan.script.title == "输出阶段增强标题"


def test_after_plugin_error_fails_without_saving_reports() -> None:
    """插件错误必须显式失败，不得静默保存未增强报告。"""

    def fail(plan, context):
        raise PluginError("专业版增强失败")

    class FailingPlugin(Plugin):
        manifest = PluginManifest(
            manifest_version="1.0",
            plugin=PluginMetadata(
                plugin_id="example.failing",
                plugin_version="1.0.0",
                edition="professional",
                capabilities=[],
            ),
            entrypoint="example.failing:Plugin",
            permissions=["workflow.extend"],
        )

        def enhancers(self):
            return (FilmPlanEnhancer("after", fail),)

    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(
        FailingPlugin()
    )
    reports: list[WorkflowState] = []
    nodes = _output_nodes(registry, reports)
    state = WorkflowState.from_raw_script(
        "原始剧本", script_id="SN_FAIL", task_id="TSK_FAIL"
    )

    with pytest.raises(PluginError, match="专业版增强失败"):
        nodes.generate_output_node(state)

    assert reports == []
    assert state.output.workflow_status == "failed"
    assert state.output.final_output == {"error": "专业版增强失败"}


def test_task_lifecycle_requires_injected_workflow_factory() -> None:
    """未注入工作流工厂时明确拒绝创建默认管线，避免反向依赖具体实现。"""
    service = TaskLifecycleService(
        TaskRepository(task_ttl_seconds=60),
        WorkflowRegistry(),
        plugin_registry=PluginRegistry(),
    )

    with pytest.raises(RuntimeError, match="workflow_factory"):
        service.get_workflow("SN_INJECT", "TSK_INJECT", ShotConfig())


def test_task_lifecycle_uses_injected_workflow_factory() -> None:
    """工作流工厂由装配层注入，lifecycle 只负责缓存与调用。"""
    captured = {}
    sentinel = object()

    def factory(script_id, task_id, config):
        captured.update(script_id=script_id, task_id=task_id, config=config)
        return sentinel

    service = TaskLifecycleService(
        TaskRepository(task_ttl_seconds=60),
        WorkflowRegistry(),
        workflow_factory=factory,
    )

    assert service.get_workflow("SN_INJECT", "TSK_INJECT", ShotConfig()) is sentinel
    assert captured["script_id"] == "SN_INJECT"
    assert captured["task_id"] == "TSK_INJECT"


def test_custom_pipeline_factory_keeps_two_argument_contract() -> None:
    """既有两参数 pipeline_factory 不因插件注入而破坏兼容性。"""
    service = TaskLifecycleService(
        TaskRepository(task_ttl_seconds=60), WorkflowRegistry()
    )
    sentinel = object()
    service.pipeline_factory = lambda task_id, config: sentinel

    assert service.get_workflow("SN_CUSTOM", "TSK_CUSTOM", ShotConfig()) is sentinel


def test_task_factory_forwards_registry_to_default_manager(monkeypatch) -> None:
    """任务工厂应把注册器注入默认任务管理器并保持同一实例。"""
    registry = PluginRegistry()
    captured = {}

    class FakeManager:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.plugin_registry = kwargs["plugin_registry"]

    class FakeAdapter:
        def __init__(self, **kwargs):
            captured["adapter_manager"] = kwargs["task_manager"]

    monkeypatch.setattr("penshot.adapters.neotask.factory.TaskManager", FakeManager)
    monkeypatch.setattr("penshot.adapters.neotask.factory.NeoTaskAdapter", FakeAdapter)

    factory = TaskFactory(plugin_registry=registry)

    assert captured["plugin_registry"] is registry
    assert captured["adapter_manager"] is factory.task_manager
    assert factory.plugin_registry is registry


def test_public_sdk_forwards_registry_to_task_factory(monkeypatch) -> None:
    """公开 SDK 创建入口应原样转发宿主注册器。"""
    registry = PluginRegistry()
    captured = {}

    class FakeFactory:
        task_manager = object()

    def create_factory(**kwargs):
        captured.update(kwargs)
        return FakeFactory()

    monkeypatch.setattr("penshot.sdk.client.create_task_factory", create_factory)
    monkeypatch.setattr(
        "penshot.sdk.client.PenshotFunction._start_background_loop",
        lambda self: None,
    )

    agent = create_penshot_agent(plugin_registry=registry)

    assert captured["plugin_registry"] is registry
    assert agent.plugin_registry is registry
    assert agent.task_manager is FakeFactory.task_manager
