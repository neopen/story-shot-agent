"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: function_calls.py
@Description: Function Call接口 - 供其他Python智能体调用
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/23 18:39
"""

import asyncio
import threading
from collections.abc import Callable
from typing import Any

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.media import VideoStyle
from penshot.core.domain.shot_language import ShotLanguage
from penshot.core.domain.tasks import TaskPriority, TaskResponse
from penshot.engine.ports.task import DEFAULT_TASK_TTL_SECONDS, TaskRuntimePort
from penshot.logger import error, info
from penshot.plugins import PluginRegistry
from penshot.sdk.types import PenshotResult
from penshot.utils.log_utils import print_log_exception


class PenshotFunction:
    """
    Penshot 智能体功能调用接口

    通过 TaskRuntimePort 统一管理任务队列、并发控制和任务生命周期；
    默认运行时为 NeoTask 适配器，可按需注入其他实现。
    """

    def __init__(
        self,
        config: ShotConfig | None = None,
        language: ShotLanguage = ShotLanguage.ZH,
        max_concurrent: int = 10,
        queue_size: int = 1000,
        plugin_registry: PluginRegistry | None = None,
        task_runtime: TaskRuntimePort | None = None,
    ):
        """
        初始化 Penshot 功能接口

        Args:
            config: 系统配置
            language: 输出语言
            max_concurrent: 最大并发数（默认10）
            queue_size: 队列大小（默认1000）
            plugin_registry: 宿主插件注册器
            task_runtime: 任务运行时；未提供时装配默认 NeoTask 适配器
        """
        self.config = config or ShotConfig()
        self.language = language
        self.plugin_registry = plugin_registry

        # 仅在需要默认实现时导入适配器，避免公共 SDK 硬依赖 NeoTask
        if task_runtime is None:
            from penshot.adapters.neotask.factory import create_task_factory

            task_runtime = create_task_factory(
                max_concurrent=max_concurrent,
                queue_size=queue_size,
                default_config=config,
                default_language=language,
                task_ttl_seconds=DEFAULT_TASK_TTL_SECONDS,
                plugin_registry=plugin_registry,
            )
        self.task_factory: TaskRuntimePort = task_runtime

        # 回调存储
        self._callbacks: dict[str, Callable] = {}

        # 后台任务事件循环
        self._background_loop: asyncio.AbstractEventLoop | None = None
        self._background_thread: threading.Thread | None = None
        self._start_background_loop()

        info(f"PenshotFunction 初始化完成，最大并发: {max_concurrent}")

    def _start_background_loop(self):
        """启动后台事件循环"""
        started = threading.Event()

        def run_loop():
            self._background_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._background_loop)
            started.set()
            self._background_loop.run_forever()

        self._background_thread = threading.Thread(target=run_loop, daemon=True)
        self._background_thread.start()

        # 等待循环启动（事件驱动，避免忙等占满 CPU）
        if not started.wait(timeout=5):
            error("后台事件循环启动超时")

    def _run_async_in_background(self, coro):
        """在后台事件循环中运行协程"""
        if self._background_loop is None:
            raise RuntimeError("后台事件循环未启动")
        return asyncio.run_coroutine_threadsafe(coro, self._background_loop)

    # ==================== 核心方法 ====================
    def breakdown_script(
        self,
        script_text: str,
        script_id: str | None = None,
        style: VideoStyle | None = None,
        language: ShotLanguage | None = None,
        wait_timeout: float = 300.0,
        priority: TaskPriority = TaskPriority.NORMAL,
        asset_manifest: dict[str, Any] | None = None,
    ) -> PenshotResult:
        """
        同步执行剧本分镜拆分（等待完成）

        Args:
            script_text: 剧本文本
            script_id: 剧本ID：如果是属于同一个剧本的不同请求，可以使用相同的ID，否则就是不同（可选）
            language: 输出语言
            style: 视频风格
            wait_timeout: 等待超时时间（秒）
            priority: 任务优先级
            asset_manifest: 下游回填的资产清单（asset_id -> asset_ref），可选

        Returns:
            PenshotResult: 执行结果
        """
        task_id = self.breakdown_script_async(
            script_text=script_text,
            script_id=script_id,
            style=style,
            language=language,
            priority=priority,
            asset_manifest=asset_manifest,
        )
        return self.wait_for_result(task_id, timeout=wait_timeout)

    def breakdown_script_async(
        self,
        script_text: str,
        script_id: str | None = None,
        style: VideoStyle | None = None,
        language: ShotLanguage | None = None,
        callback: Callable | None = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        asset_manifest: dict[str, Any] | None = None,
    ) -> str:
        """
        异步执行剧本分镜拆分（立即返回 task_id）

        Args:
            script_text: 剧本文本
            style: 视频风格
            script_id: 剧本ID：如果是属于同一个剧本的不同请求，可以使用相同的ID，否则就是不同（可选）
            language: 输出语言
            callback: 任务完成回调函数
            priority: 任务优先级
            asset_manifest: 下游回填的资产清单（asset_id -> asset_ref），可选

        Returns:
            str: 任务ID
        """
        # 语言随任务配置下发，由工作流在工作线程设置上下文，不改写进程全局状态
        lang = language or self.language

        # 内部回调：任务运行时会在完成时把 TaskResponse 传入
        def _internal_callback(task_response: TaskResponse):
            try:
                # 先让 PenshotFunction 自身处理完成事件（日志/内部清理/兼容行为）
                try:
                    self._on_task_complete(task_response.task_id, task_response)
                except Exception as _e:
                    # _on_task_complete 内部已经有日志与异常打印，但这里再捕获以防止阻断用户回调
                    error(f"内部任务完成处理失败: {task_response.task_id}, 错误: {_e}")
                    print_log_exception()

                # 如果有用户回调，直接调用（使用 TaskResponse 中的 task_id），避免竞态和重复调用
                if callback:
                    try:
                        user_result = PenshotResult(
                            task_id=task_response.task_id,
                            success=task_response.success,
                            status=task_response.status,
                            data=task_response.data,
                            error=task_response.error,
                            error_info=task_response.error_info,
                            agent_result=task_response.agent_result,
                            execution_result=task_response.execution_result,
                            processing_time_ms=task_response.processing_time_ms,
                        )
                        callback(user_result)
                    except Exception as e:
                        error(f"用户回调执行失败: {task_response.task_id}, 错误: {e}")
                        print_log_exception()

            except Exception as e:
                # 最外层保护，确保任何异常不会破坏任务运行时的流程
                error(f"任务回调处理异常: {e!s}")
                print_log_exception()

        # 使用任务运行时提交，运行时会在任务完成时调用上面的 _internal_callback
        _script_id2, task_id = self.task_factory.submit(
            script_id=script_id,
            script=script_text,
            style=style,
            config=self.config,
            language=lang,
            priority=priority,
            asset_manifest=asset_manifest,
            # callback=lambda r: self._on_task_complete(task_id, r)
            callback=_internal_callback,
        )

        return task_id

    def _on_task_complete(self, task_id: str, task_response: TaskResponse):
        """任务完成回调"""
        # task_response 已经是 TaskResponse，直接使用
        result = PenshotResult(
            task_id=task_response.task_id,
            success=task_response.success,
            status=task_response.status,
            data=task_response.data,  # 直接是业务数据
            error=task_response.error,
            error_info=task_response.error_info,
            agent_result=task_response.agent_result,
            execution_result=task_response.execution_result,
            processing_time_ms=task_response.processing_time_ms,
        )

        # 触发用户回调
        if task_id in self._callbacks:
            callback = self._callbacks[task_id]
            try:
                callback(result)
            except Exception as e:
                error(f"回调失败: {task_id}, 错误: {e!s}")
                print_log_exception()
            finally:
                del self._callbacks[task_id]

    # ==================== 状态查询方法 ====================

    def get_task_status(self, task_id: str) -> dict | None:
        """
        获取任务状态（增强版）

        返回包含详细进度信息的字典
        """
        status = self.task_factory.get_status(task_id)
        if not status:
            return None

        # 构建详细进度信息
        result = {
            "task_id": status.task_id,
            "status": status.status,
            "stage": status.stage,
            "stage_name": status.stage_name
            if hasattr(status, "stage_name")
            else status.stage,
            "progress": status.progress,
            "created_at": status.created_at,
            "updated_at": status.updated_at,
            "error": status.error_message,
        }

        # 添加详细阶段进度
        if hasattr(status, "current_stage") and status.current_stage:
            result["current_stage"] = status.current_stage

        if hasattr(status, "stages_progress") and status.stages_progress:
            result["stages_progress"] = status.stages_progress

        return result

    def get_task_result(self, task_id: str) -> PenshotResult | None:
        """
        获取任务结果

        Args:
            task_id: 任务ID

        Returns:
            PenshotResult: 任务结果
        """
        result = self.task_factory.get_result(task_id)
        if not result:
            return None

        return PenshotResult(
            task_id=result.task_id,
            success=result.success,
            status=result.status,
            data=result.data,
            error=result.error,
            error_info=result.error_info,
            agent_result=result.agent_result,
            execution_result=result.execution_result,
            processing_time_ms=result.processing_time_ms,
        )

    def wait_for_result(
        self, task_id: str, timeout: float = 300.0
    ) -> PenshotResult | None:
        """
        同步等待任务完成

        Args:
            task_id: 任务ID
            timeout: 超时时间（秒）

        Returns:
            PenshotResult: 任务结果
        """
        task_response = self.task_factory.wait_for_result(
            task_id=task_id,
            timeout=timeout,
        )

        if not task_response:
            return None

        # task_response 已经是 TaskResponse，直接使用
        return PenshotResult(
            task_id=task_response.task_id,
            success=task_response.success,
            status=task_response.status,
            data=task_response.data,
            error=task_response.error,
            error_info=task_response.error_info,
            agent_result=task_response.agent_result,
            execution_result=task_response.execution_result,
            processing_time_ms=task_response.processing_time_ms,
        )

    async def wait_for_result_async(
        self, task_id: str, timeout: float = 300.0, poll_interval: float = 0.5
    ) -> PenshotResult:
        """
        异步等待任务完成

        Args:
            task_id: 任务ID
            timeout: 超时时间（秒）
            poll_interval: 轮询间隔（秒）

        Returns:
            PenshotResult: 任务结果
        """
        result = await self.task_factory.wait_for_result_async(
            task_id=task_id, timeout=timeout, poll_interval=poll_interval
        )

        return PenshotResult(
            task_id=result.task_id,
            success=result.success,
            status=result.status,
            data=result.data,
            error=result.error,
            error_info=result.error_info,
            agent_result=result.agent_result,
            execution_result=result.execution_result,
            processing_time_ms=result.processing_time_ms,
        )

    # ==================== 任务管理方法 ====================

    def cancel_task(self, task_id: str) -> bool:
        """
        取消任务

        Args:
            task_id: 任务ID

        Returns:
            bool: 是否成功取消
        """
        return self.task_factory.cancel(task_id)

    def batch_breakdown(
        self,
        scripts: list[str],
        language: ShotLanguage | None = None,
        wait_timeout: float = 600.0,
        priority: TaskPriority = TaskPriority.NORMAL,
        asset_manifests: list[dict[str, Any] | None] | None = None,
    ) -> list[PenshotResult]:
        """
        批量处理多个剧本（同步，等待全部完成）

        Args:
            asset_manifests: 与 scripts 按下标对应的资产回填清单，可选
        """
        results = self.task_factory.batch(
            scripts=scripts,
            config=self.config,
            language=language.value if language else self.language.value,
            priority=priority,
            timeout=wait_timeout,
            asset_manifests=asset_manifests,
        )

        # 每个 result 已经是 TaskResponse
        return [
            PenshotResult(
                task_id=r.task_id,
                success=r.success,
                status=r.status,
                data=r.data,  # 直接是业务数据
                error=r.error,
                error_info=r.error_info,
                agent_result=r.agent_result,
                execution_result=r.execution_result,
                processing_time_ms=r.processing_time_ms,
            )
            for r in results
        ]

    async def batch_breakdown_async(
        self,
        scripts: list[str],
        language: ShotLanguage | None = None,
        max_concurrent: int = 3,
        priority: TaskPriority = TaskPriority.NORMAL,
        asset_manifests: list[dict[str, Any] | None] | None = None,
    ) -> list[PenshotResult]:
        """
        批量处理多个剧本（异步，支持并发控制）

        Args:
            asset_manifests: 与 scripts 按下标对应的资产回填清单，可选
        """
        results = await self.task_factory.batch_async(
            scripts=scripts,
            config=self.config,
            language=language.value if language else self.language.value,
            priority=priority,
            max_concurrent=max_concurrent,
            asset_manifests=asset_manifests,
        )

        return [
            PenshotResult(
                task_id=r.task_id,
                success=r.success,
                status=r.status,
                data=r.data,  # 直接是业务数据
                error=r.error,
                error_info=r.error_info,
                agent_result=r.agent_result,
                execution_result=r.execution_result,
                processing_time_ms=r.processing_time_ms,
            )
            for r in results
        ]

    # ==================== 队列监控方法 ====================

    def get_queue_status(self) -> dict[str, Any]:
        """
        获取队列状态

        Returns:
            Dict: 队列状态信息
        """
        return self.task_factory.get_queue_status()

    def get_stats(self) -> dict[str, Any]:
        """
        获取统计信息

        Returns:
            Dict: 统计信息
        """
        return self.task_factory.get_stats()

    def set_max_concurrent(self, max_concurrent: int):
        """
        动态设置最大并发数

        Args:
            max_concurrent: 最大并发数
        """
        self.task_factory.set_max_concurrent(max_concurrent)
        info(f"最大并发数已调整为: {max_concurrent}")

    # ==================== 生命周期管理 ====================

    def shutdown(self):
        """
        关闭 Penshot 功能接口

        等待所有任务完成后关闭
        """
        info("正在关闭 PenshotFunction...")
        # 使用异步方式关闭
        future = self._run_async_in_background(
            self.task_factory.shutdown(wait_for_completion=True, timeout=30)
        )
        try:
            future.result(timeout=35)
        except Exception as e:
            error(f"关闭时发生错误: {e!s}")

        # 停止后台事件循环
        if self._background_loop:
            self._background_loop.call_soon_threadsafe(self._background_loop.stop)
        if self._background_thread:
            self._background_thread.join(timeout=5)

        info("PenshotFunction 已关闭")


# ==================== 便捷函数 ====================


def create_penshot_agent(
    config: ShotConfig | None = None,
    language: ShotLanguage = ShotLanguage.ZH,
    max_concurrent: int = 10,
    queue_size: int = 1000,
    plugin_registry: PluginRegistry | None = None,
    task_runtime: TaskRuntimePort | None = None,
) -> PenshotFunction:
    """
    创建 Penshot 智能体实例

    Args:
        config: 系统配置
        language: 输出语言
        max_concurrent: 最大并发数
        queue_size: 队列大小
        plugin_registry: 宿主插件注册器
        task_runtime: 任务运行时；未提供时装配默认 NeoTask 适配器

    Returns:
        PenshotFunction: 智能体实例
    """
    return PenshotFunction(
        config=config,
        language=language,
        max_concurrent=max_concurrent,
        queue_size=queue_size,
        plugin_registry=plugin_registry,
        task_runtime=task_runtime,
    )
