"""任务门面。

任务状态、队列、存储、批次与恢复由 NeoTask 统一管理；本模块只负责
业务参数装配、工作流工厂注入和对外响应转换。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from penshot.adapters.neotask.adapter import NeoTaskAdapter
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.shot_language import ShotLanguage
from penshot.core.domain.tasks import (
    BatchTaskResponse,
    ProcessingStatus,
    TaskPriority,
    TaskResponse,
    TaskStatus,
)
from penshot.engine.ports.capabilities import (
    CapabilityRequirement,
    negotiate_capabilities,
    parse_requirements,
    requirement_labels,
)
from penshot.engine.ports.registry import PortName, resolve_port
from penshot.engine.ports.task import DEFAULT_TASK_TTL_SECONDS
from penshot.logger import debug, info
from penshot.plugins import PluginRegistry


class TaskFactory:
    """任务门面：装配 NeoTask 执行器与 PenShot 工作流。"""

    def __init__(
        self,
        max_concurrent: int = 10,
        queue_size: int = 1000,
        default_config: ShotConfig | None = None,
        default_language: ShotLanguage = ShotLanguage.ZH,
        task_ttl_seconds: int = 86400,
        storage_type: str = "sqlite",
        sqlite_path: str = "data/neotask.db",
        redis_url: str | None = None,
        plugin_registry: PluginRegistry | None = None,
    ):
        self.default_config = default_config or ShotConfig()
        self.default_language = default_language
        self.plugin_registry = plugin_registry
        # 插件端口：显式默认实现不存在，未提供时走社区装配
        self._workflow_factory = resolve_port(
            None, PortName.WORKFLOW_FACTORY, plugin_registry, None
        )
        self._human_decision = resolve_port(
            None, PortName.HUMAN_DECISION, plugin_registry, None
        )
        self.processor = NeoTaskAdapter(
            workflow_factory=self._create_workflow,
            max_concurrent=max_concurrent,
            queue_size=queue_size,
            task_ttl_seconds=task_ttl_seconds,
            storage_type=storage_type,
            sqlite_path=sqlite_path,
            redis_url=redis_url,
        )
        # 控制台审批桥按需惰性创建：只在真正进入人工审批时启动读输入线程
        self._console_bridge: Any = None
        info(f"任务工厂初始化完成，最大并发: {max_concurrent}")

    def _get_console_bridge(self) -> Any:
        """创建（或复用）控制台人工审批桥。"""
        if self._console_bridge is None:
            from penshot.adapters.neotask.human import ConsoleApprovalBridge

            self._console_bridge = ConsoleApprovalBridge(
                self.processor.signal_task,
                status_func=self.processor.get_status,
                pending_func=self.processor.get_pending_approval,
            )
        return self._console_bridge

    def _task_config(
        self,
        config: ShotConfig | None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None,
        language: ShotLanguage | str | None = None,
    ) -> ShotConfig:
        """解析任务配置；显式能力要求与语言写入配置副本，不污染调用方对象。"""
        task_config = config or self.default_config
        changes: dict[str, Any] = {}
        if required_capabilities is not None:
            changes["required_capabilities"] = list(
                requirement_labels(required_capabilities)
            )
        # 语言随任务配置一起传递，工作线程据此设置上下文，不依赖进程全局状态
        language_value = getattr(language, "value", language)
        if language_value:
            changes["language"] = str(language_value)
        return replace(task_config, **changes) if changes else task_config

    def _negotiate_required_capabilities(self, config: Any) -> None:
        """协商任务配置中的必需能力；缺失时在提交或恢复阶段失败。"""
        labels = getattr(config, "required_capabilities", None) or []
        if not labels:
            return
        negotiate_capabilities(parse_requirements(labels), self.plugin_registry)

    def _create_workflow(self, script_id: str, task_id: str, config: Any):
        """按任务创建工作流；具体实现延迟导入，避免核心路径依赖可选框架。"""
        # 恢复或重建工作流时重新协商，避免插件能力在进程重启后缺失
        self._negotiate_required_capabilities(config)
        if self._workflow_factory is not None:
            return self._workflow_factory(script_id, task_id, config)

        from penshot.adapters.neotask.human import NeoTaskHumanDecisionPort
        from penshot.engine.community.workflow.workflow_pipeline import (
            MultiAgentPipeline,
        )

        timeout = getattr(config, "human_intervention_timeout", None)
        if timeout is None or timeout <= 0:
            timeout = ShotConfig().human_intervention_timeout
        human_decision_port = self._human_decision
        if human_decision_port is None:
            # 异步任务统一使用暂停/恢复协议，暂停后由控制台审批桥接管输入
            human_decision_port = NeoTaskHumanDecisionPort(
                timeout=timeout,
                console_bridge=self._get_console_bridge(),
            )
        return MultiAgentPipeline(
            script_id,
            task_id,
            config,
            self.processor,
            plugin_registry=self.plugin_registry,
            human_decision_port=human_decision_port,
        )

    # ==================== 提交 ====================

    def submit(
        self,
        script: str,
        script_id: str | None = None,
        style: Any = None,
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback: Callable[[TaskResponse], Any] | None = None,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
        batch_id: str | None = None,
        batch_index: int | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
    ) -> tuple[str, str]:
        """提交任务，立即返回 (script_id, task_id)。

        ``required_capabilities`` 为空时使用配置中已有的能力要求；
        提交前完成协商，缺失能力直接失败，不进入任务队列。
        """
        task_config = self._task_config(config, required_capabilities, language)
        self._negotiate_required_capabilities(task_config)
        script_id, task_id = self.processor.submit(
            script=script,
            script_id=script_id,
            style=style,
            config=task_config,
            asset_manifest=asset_manifest,
            callback_url=callback_url,
            priority=priority,
            batch_id=batch_id,
            batch_index=batch_index,
            callback=callback,
        )
        debug(f"[TaskFactory] 任务已提交: {task_id}")
        return script_id, task_id

    def submit_and_wait(
        self,
        script: str,
        script_id: str | None = None,
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 300,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
    ) -> TaskResponse:
        """提交任务并同步等待完成。"""
        _, task_id = self.submit(
            script=script,
            script_id=script_id,
            config=config,
            language=language,
            priority=priority,
            callback_url=callback_url,
            asset_manifest=asset_manifest,
            required_capabilities=required_capabilities,
        )
        return self.wait_for_result(task_id, timeout)

    async def submit_and_wait_async(
        self,
        script: str,
        script_id: str | None = None,
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 300,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
    ) -> TaskResponse:
        """提交任务并异步等待完成。"""
        _, task_id = self.submit(
            script=script,
            script_id=script_id,
            config=config,
            language=language,
            priority=priority,
            callback_url=callback_url,
            asset_manifest=asset_manifest,
            required_capabilities=required_capabilities,
        )
        return await self.wait_for_result_async(task_id, timeout)

    # ==================== 查询 ====================

    def get_status(self, task_id: str) -> ProcessingStatus | None:
        """获取任务状态。"""
        return self.processor.get_status(task_id)

    def get_result(self, task_id: str) -> TaskResponse | None:
        """获取任务结果。"""
        return self.processor.get_result(task_id)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """读取任务详情。"""
        return self.processor.get_task(task_id)

    def list_tasks(self) -> list[str]:
        """读取全部任务 ID。"""
        return self.processor.list_tasks()

    def list_task_details(
        self, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        """分页读取任务详情。"""
        return self.processor.list_task_details(limit=limit, offset=offset)

    def get_pending_tasks(self, max_age_hours: int = 2) -> list[dict[str, Any]]:
        """读取未完成任务。"""
        return self.processor.get_pending_tasks(max_age_hours=max_age_hours)

    def get_waiting_approval_tasks(
        self, max_age_hours: int = 2
    ) -> list[dict[str, Any]]:
        """读取等待人工审批的任务。"""
        return self.processor.get_waiting_approval_tasks(max_age_hours=max_age_hours)

    def get_tasks_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        """按批次读取任务。"""
        return self.processor.get_tasks_by_batch(batch_id)

    def wait_for_result(self, task_id: str, timeout: float = 300) -> TaskResponse:
        """同步等待任务终态。"""
        return self.processor.wait_for_result(task_id, timeout)

    async def wait_for_result_async(
        self, task_id: str, timeout: float = 300, poll_interval: float = 0.5
    ) -> TaskResponse:
        """异步等待任务终态。"""
        return await self.processor.wait_for_result_async(task_id, timeout)

    # ==================== 批量 ====================

    def batch(
        self,
        scripts: list[str],
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 600,
        callback_url: str | None = None,
        asset_manifests: list[dict[str, Any] | None] | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
    ) -> list[TaskResponse]:
        """批量提交并同步等待全部完成。"""
        requirements = (
            requirement_labels(required_capabilities)
            if required_capabilities is not None
            else None
        )
        task_ids = []
        for index, script in enumerate(scripts):
            _, task_id = self.submit(
                script=script,
                config=config,
                language=language,
                priority=priority,
                callback_url=callback_url,
                asset_manifest=self._manifest_at(asset_manifests, index),
                required_capabilities=requirements,
            )
            task_ids.append(task_id)
        return [self.wait_for_result(task_id, timeout) for task_id in task_ids]

    async def batch_async(
        self,
        scripts: list[str],
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 600,
        callback_url: str | None = None,
        max_concurrent: int = 5,
        asset_manifests: list[dict[str, Any] | None] | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
    ) -> list[TaskResponse]:
        """批量提交并异步等待全部完成。"""
        requirements = (
            requirement_labels(required_capabilities)
            if required_capabilities is not None
            else None
        )
        semaphore = asyncio.Semaphore(max_concurrent)

        async def process_one(
            script: str, manifest: dict[str, Any] | None
        ) -> TaskResponse:
            async with semaphore:
                return await self.submit_and_wait_async(
                    script=script,
                    config=config,
                    language=language,
                    priority=priority,
                    timeout=timeout,
                    callback_url=callback_url,
                    asset_manifest=manifest,
                    required_capabilities=requirements,
                )

        tasks = [
            process_one(script, self._manifest_at(asset_manifests, index))
            for index, script in enumerate(scripts)
        ]
        return await asyncio.gather(*tasks)

    def batch_submit(
        self,
        scripts: list[str],
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback_url: str | None = None,
        asset_manifests: list[dict[str, Any] | None] | None = None,
        batch_id: str | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
    ) -> BatchTaskResponse:
        """批量提交，不等待完成。"""
        batch_id = batch_id or self._generate_batch_id()
        requirements = (
            requirement_labels(required_capabilities)
            if required_capabilities is not None
            else None
        )
        task_ids = []
        for index, script in enumerate(scripts):
            _, task_id = self.submit(
                script=script,
                config=config,
                language=language,
                priority=priority,
                callback_url=callback_url,
                asset_manifest=self._manifest_at(asset_manifests, index),
                batch_id=batch_id,
                batch_index=index,
                required_capabilities=requirements,
            )
            task_ids.append(task_id)
        return BatchTaskResponse(
            batch_id=batch_id,
            total_tasks=len(task_ids),
            task_ids=task_ids,
            status=TaskStatus.PENDING,
        )

    def batch_get_status(self, batch_id: str) -> list[ProcessingStatus]:
        """获取批次任务状态。"""
        return [
            status
            for task in self.processor.get_tasks_by_batch(batch_id)
            if (status := self.get_status(task["task_id"])) is not None
        ]

    def batch_get_results(self, batch_id: str) -> list[TaskResponse]:
        """获取批次任务结果。"""
        return [
            result
            for task in self.processor.get_tasks_by_batch(batch_id)
            if (result := self.get_result(task["task_id"])) is not None
        ]

    @staticmethod
    def _manifest_at(
        asset_manifests: list[dict[str, Any] | None] | None, index: int
    ) -> dict[str, Any] | None:
        """按脚本下标取回填清单；缺省或越界返回 None。"""
        if not asset_manifests or index >= len(asset_manifests):
            return None
        return asset_manifests[index]

    # ==================== 控制 ====================

    def cancel(self, task_id: str) -> bool:
        """取消任务。"""
        return self.processor.cancel_task(task_id)

    def signal(self, task_id: str, payload: dict[str, Any] | None = None) -> bool:
        """向等待人工审批的任务提交审批结果。"""
        return self.processor.signal_task(task_id, payload)

    def get_pending_approval(self, task_id: str) -> dict[str, Any] | None:
        """读取任务当前的审批上下文。"""
        return self.processor.get_pending_approval(task_id)

    def get_queue_status(self) -> dict[str, Any]:
        """获取队列状态。"""
        return self.processor.get_queue_status()

    def get_stats(self) -> dict[str, Any]:
        """获取统计信息。"""
        return self.processor.get_stats()

    def set_max_concurrent(self, max_concurrent: int):
        """设置最大并发数。"""
        self.processor.set_max_concurrent(max_concurrent)
        info(f"最大并发数已调整为: {max_concurrent}")

    def recover_pending_tasks(self, max_age_hours: int = 2) -> int:
        """恢复年龄范围内的 PENDING 任务。"""
        recovered_ids = self.processor.recover_pending_tasks(max_age_hours)
        info(f"已恢复 {len(recovered_ids)} 个任务（{max_age_hours}小时内）")
        return len(recovered_ids)

    def recover_waiting_approval_tasks(self, max_age_hours: int = 2) -> int:
        """恢复等待人工审批的任务，使其从检查点重新进入审批节点。"""
        recovered_ids = self.processor.recover_waiting_approval_tasks(max_age_hours)
        if recovered_ids:
            info(f"已恢复 {len(recovered_ids)} 个待审批任务（{max_age_hours}小时内）")
        return len(recovered_ids)

    async def shutdown(self, wait_for_completion: bool = True, timeout: float = 30):
        """关闭任务工厂。"""
        info("正在关闭任务工厂...")
        await self.processor.shutdown(wait_for_completion, timeout)
        info("任务工厂已关闭")

    def _generate_batch_id(self) -> str:
        """生成批次 ID。"""
        import random

        return (
            "BCH"
            + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            + str(random.randint(1000, 9999))
        )


def create_task_factory(
    max_concurrent: int = 10,
    queue_size: int = 1000,
    default_config: ShotConfig | None = None,
    default_language: ShotLanguage = ShotLanguage.ZH,
    task_ttl_seconds: int = DEFAULT_TASK_TTL_SECONDS,
    storage_type: str = "sqlite",
    sqlite_path: str = "data/neotask.db",
    redis_url: str | None = None,
    plugin_registry: PluginRegistry | None = None,
) -> TaskFactory:
    """创建任务工厂实例。"""
    return TaskFactory(
        max_concurrent=max_concurrent,
        queue_size=queue_size,
        default_config=default_config,
        default_language=default_language,
        task_ttl_seconds=task_ttl_seconds,
        storage_type=storage_type,
        sqlite_path=sqlite_path,
        redis_url=redis_url,
        plugin_registry=plugin_registry,
    )


__all__ = ["DEFAULT_TASK_TTL_SECONDS", "TaskFactory", "create_task_factory"]
