"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: task_lifecycle_service.py
@Description: 任务生命周期服务 - 负责任务状态机管理和生命周期控制
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/4/29
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Callable
from dataclasses import is_dataclass
from datetime import datetime, timezone
from enum import Enum
from threading import RLock
from typing import TYPE_CHECKING, Any

from penshot.harness.lifecycle.task_models import TaskStage, TaskStatus
from penshot.harness.security.ssrf import (
    IpValidator,
    post_json_pinned,
    validate_callback_url,
)
from penshot.logger import debug, error, info, warning
from penshot.utils.hash_utils import text_to_id
from penshot.utils.obj_utils import obj_to_dict

from .task_repository import TaskRepository
from .workflow_registry import WorkflowRegistry

if TYPE_CHECKING:
    from penshot.agents.base.base_models import VideoStyle
    from penshot.config.shot_config import ShotConfig
    from penshot.engine.ports.task import WorkflowFactoryPort
    from penshot.plugins import PluginRegistry


class TaskLifecycleService:
    """负责任务状态机管理和生命周期控制。"""

    def __init__(
        self,
        repository: TaskRepository,
        workflow_registry: WorkflowRegistry,
        task_ttl_seconds: int = 86400,
        plugin_registry: PluginRegistry | None = None,
        workflow_factory: WorkflowFactoryPort | None = None,
        default_config_factory: Callable[[], Any] | None = None,
    ):
        self.repository = repository
        self.workflow_registry = workflow_registry
        self.task_ttl_seconds = task_ttl_seconds
        self.plugin_registry = plugin_registry
        self.workflow_factory = workflow_factory
        # 兼容旧调用方：pipeline_factory(task_id, config) 优先于新工厂
        self.pipeline_factory = None
        self.default_config_factory = default_config_factory
        self._metrics = {"created": 0, "completed": 0, "failed": 0}
        self._lock = RLock()
        # 保存后台回调任务引用，防止任务被垃圾回收提前中断
        self._callback_tasks: set = set()

    def _default_config(self) -> Any:
        """生成默认运行配置；未装配工厂时返回空映射。"""
        if self.default_config_factory is None:
            return {}
        return self.default_config_factory()

    # ==================== ID生成方法 ====================
    def _generate_script_code(self, script: str) -> str:
        return text_to_id(script, 3)

    def _generate_script_id(self, script_code: str) -> str:
        # return "NP" + datetime.now().strftime("%y%m") + script_code
        return "SN" + script_code

    def _generate_task_id(self, script_code: str) -> str:
        """生成任务ID"""
        return (
            "TSK"
            + script_code[:6]
            + datetime.now().strftime("%y%m%d%H%M")
            + str(random.randint(1000, 9999))
        )

    # ==================== 序列化方法 ====================
    def _safe_serialize(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, datetime):
            try:
                return value.isoformat()
            except Exception as e:
                warning(f"日期序列化失败: {e}")
                return str(value)
        if is_dataclass(value):
            try:
                return {k: self._safe_serialize(v) for k, v in vars(value).items()}
            except Exception as e:
                error(f"数据类序列化失败: {e}")
                return str(value)
        if isinstance(value, dict):
            res = {}
            for k, v in value.items():
                try:
                    key = str(k)
                except Exception as e:
                    warning(f"字典键序列化失败: {e}")
                    key = json.dumps(k, default=str)
                res[key] = self._safe_serialize(v)
            return res
        if isinstance(value, (list, tuple, set)):
            return [self._safe_serialize(v) for v in value]
        if isinstance(value, Enum):
            return getattr(value, "value", getattr(value, "name", str(value)))
        try:
            return json.loads(json.dumps(value))
        except Exception as e:
            debug(f"JSON序列化失败: {e}")
            return str(value)

    def _serialize_config(self, config: Any) -> dict[str, Any]:
        try:
            if config is None:
                return {}
            # 统一用 obj_to_dict 归一化：同一份配置无论是原始的 ShotConfig 对象，
            # 还是任务记录里 JSON 反序列化后的 dict，都会得到一致的序列化结果，
            # 从而保证工作流缓存键在“创建”和“清理”两侧始终一致。
            return self._safe_serialize(obj_to_dict(config)) or {}
        except Exception as e:
            error(f"配置序列化失败: {e}")
            return {"raw": str(config)}

    def _workflow_key(self, config: Any, task_id: str | None = None) -> str:
        """生成工作流缓存键（与 get_workflow 使用同一套算法，供缓存清理复用）

        键中包含 task_id，保证管线实例按任务隔离：管线内部持有 task_id/script_id
        与检查点连接，跨任务复用会导致检查点写入错误的时间线。
        """
        try:
            payload_data = self._serialize_config(config)
            if task_id:
                payload_data = {**payload_data, "_task_id": task_id}
            payload = json.dumps(payload_data, sort_keys=True, ensure_ascii=False)
        except Exception as e:
            warning(f"生成工作流键失败: {e}")
            payload = f"{task_id}:{config}"
        import uuid

        return str(uuid.uuid5(uuid.NAMESPACE_DNS, payload))

    # ==================== 核心业务方法 ====================
    def create_task(
        self,
        script: str,
        script_id: str | None = None,
        style: VideoStyle | None = None,
        config: ShotConfig | None = None,
        asset_manifest: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """
        创建任务

        Args:
            script: 剧本内容
            script_id: 剧本ID（可选）
            style: 视频风格（可选）
            config: 配置（可选）
            asset_manifest: 下游回填的资产清单（可选，JSON 可序列化）

        Returns:
            (script_id, task_id)
        """
        if not isinstance(script, str) or not script.strip():
            raise ValueError("script must be a non-empty string")

        script_code = self._generate_script_code(script)
        script_id = script_id or self._generate_script_id(script_code)
        task_id = self._generate_task_id(script_code)
        shot_config = config or self._default_config()
        if style is not None:
            style_value = getattr(style, "value", style)
            if isinstance(shot_config, dict):
                shot_config["default_style"] = style_value
            else:
                shot_config.default_style = style_value

        record = {
            "task_id": task_id,
            "script_id": script_id,
            "script": script,
            "config": shot_config,
            # 下游回填的资产清单（asset_id -> asset_ref），随任务持久化
            "asset_manifest": asset_manifest,
            "status": TaskStatus.PENDING,
            "stage": TaskStage.INIT.code,
            "progress": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "result": None,
            "error": None,
            "callbacks": [],
        }

        self.repository.create_task(task_id, record, raw_config=shot_config)

        with self._lock:
            self._metrics["created"] += 1

        info(f"创建任务: {task_id}")
        return script_id, task_id

    def restore_task_projection(
        self,
        task_id: str,
        data: dict[str, Any],
        created_at: str | None = None,
    ) -> bool:
        """从 NeoTask 持久化输入恢复进程内的 PenShot 阶段投影。"""
        if self.repository.read_task(task_id) is not None:
            return False

        now = datetime.now(timezone.utc).isoformat()
        config = data.get("config") or {}
        record = {
            "task_id": task_id,
            "script_id": data.get("script_id"),
            "script": data.get("script", ""),
            "config": config,
            "asset_manifest": data.get("asset_manifest"),
            "callback_url": data.get("callback_url"),
            "status": TaskStatus.PENDING,
            "stage": TaskStage.INIT.code,
            "progress": 0,
            "created_at": created_at or now,
            "updated_at": now,
            "result": None,
            "error": None,
            "callbacks": [],
        }
        self.repository.create_task(task_id, record, raw_config=config)
        info(f"已恢复任务阶段投影: {task_id}")
        return True

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """获取任务信息"""
        return self.repository.read_task(task_id)

    def update_progress(
        self,
        task_id: str,
        stage: Any,
        progress: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> bool:
        """
        更新任务详细进度

        Args:
            task_id: 任务ID
            stage: 当前阶段（运行生命周期或业务阶段，也接受阶段代码字符串）
            progress: 该阶段进度百分比
            details: 阶段详细信息

        Returns:
            是否成功
        """
        if isinstance(stage, str):
            stage = TaskStage.from_code(stage)
        if stage is None:
            warning(f"未知阶段: {stage}")
            return False
        stage_code = stage.code

        def updater(rec: dict[str, Any]) -> None:
            current_status = rec.get("status")
            if current_status not in [
                TaskStatus.SUCCESS.value,
                TaskStatus.FAILED.value,
                TaskStatus.CANCELLED.value,
            ]:
                rec["status"] = TaskStatus.PROCESSING.value

            rec["current_stage"] = stage_code
            rec["stage"] = stage_code
            rec["updated_at"] = datetime.now(timezone.utc).isoformat()
            rec.setdefault("progress_details", {})

            if stage_code not in rec["progress_details"]:
                rec["progress_details"][stage_code] = {
                    "name": stage.name,
                    "progress": 0,
                    "status": "processing",
                    "started_at": datetime.now(timezone.utc).isoformat(),
                }

            stage_detail = rec["progress_details"][stage_code]
            if progress is not None:
                stage_detail["progress"] = progress
            if details:
                stage_detail["details"] = details

            try:
                rec["progress"] = self._calculate_overall_progress(
                    rec["progress_details"]
                )
            except Exception as e:
                error(f"计算整体进度失败: {e}")
                rec["progress"] = 0

        updated = self.repository.update_task(task_id, updater)
        if not updated:
            warning(f"更新进度详情时未找到任务: {task_id}")
        return updated

    def complete_stage(
        self, task_id: str, stage: Any, result: dict[str, Any] | None = None
    ) -> bool:
        """
        完成一个阶段

        Args:
            task_id: 任务ID
            stage: 完成的阶段（运行生命周期或业务阶段）
            result: 阶段结果

        Returns:
            是否成功
        """
        if isinstance(stage, str):
            stage = TaskStage.from_code(stage)
        if stage is None:
            warning(f"未知阶段: {stage}")
            return False

        def updater(rec: dict[str, Any]) -> None:
            rec.setdefault("progress_details", {})

            if stage.code in rec["progress_details"]:
                rec["progress_details"][stage.code]["progress"] = 100
                rec["progress_details"][stage.code]["status"] = "completed"
                rec["progress_details"][stage.code]["completed_at"] = datetime.now(
                    timezone.utc
                ).isoformat()
            else:
                debug(f"阶段 {stage.code} 不在进度详情中")

            if result:
                rec.setdefault("stage_results", {})
                rec["stage_results"][stage.code] = result

            try:
                rec["progress"] = self._calculate_overall_progress(
                    rec["progress_details"]
                )
            except Exception as e:
                error(f"计算整体进度失败: {e}")
                rec["progress"] = rec.get("progress", 0)

            rec["updated_at"] = datetime.now(timezone.utc).isoformat()

        updated = self.repository.update_task(task_id, updater)
        if not updated:
            warning(f"完成阶段时未找到任务: {task_id}")
        return updated

    def _calculate_overall_progress(self, progress_details: dict) -> float:
        """计算整体进度"""
        max_progress = 0
        for stage_code, detail in progress_details.items():
            stage = TaskStage.from_code(stage_code)
            if stage:
                weight = stage.weight
                if detail.get("status") == "completed":
                    max_progress = max(max_progress, weight)
                elif detail.get("status") == "processing":
                    stage_progress = weight + (detail.get("progress", 0) / 100) * 10
                    max_progress = max(max_progress, stage_progress)
        return min(100, max_progress)

    def update_task_result(self, task_id: str, partial_result: dict[str, Any]) -> bool:
        """更新任务部分结果"""

        def updater(rec: dict[str, Any]) -> None:
            cur = rec.get("result") or {}
            if not isinstance(cur, dict):
                cur = {}
            try:
                cur.update(partial_result)
            except Exception as e:
                error(f"结果合并失败: {e}")
                cur = partial_result
            rec["result"] = cur
            rec["updated_at"] = datetime.now(timezone.utc).isoformat()

        return self.repository.update_task(task_id, updater)

    def complete_task(self, task_id: str, result: dict[str, Any]) -> None:
        """
        完成任务

        Args:
            task_id: 任务ID
            result: 任务结果
        """
        success = result.get("success", False)

        def updater(rec: dict[str, Any]) -> None:
            rec.update(
                {
                    "status": TaskStatus.SUCCESS if success else TaskStatus.FAILED,
                    "result": result,
                    "error": result.get("error"),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            )

        updated = self.repository.update_task(task_id, updater)
        if not updated:
            warning(f"完成任务时未找到任务: {task_id}")
            return

        with self._lock:
            if success:
                self._metrics["completed"] += 1
                info(f"任务完成: {task_id}")
            else:
                self._metrics["failed"] += 1
                warning(f"任务失败: {task_id}, error={result.get('error')}")

        self._try_trigger_callback(task_id, result)
        self._cleanup_workflow_cache(task_id)

    def fail_task(self, task_id: str, error_message: str) -> None:
        """
        标记任务失败

        Args:
            task_id: 任务ID
            error_message: 错误信息
        """

        def updater(rec: dict[str, Any]) -> None:
            rec.update(
                {
                    "status": TaskStatus.FAILED,
                    "error": error_message,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )

        updated = self.repository.update_task(task_id, updater)
        if not updated:
            warning(f"失败任务时未找到任务: {task_id}")
            return

        with self._lock:
            self._metrics["failed"] += 1
            warning(f"任务失败: {task_id}, error={error_message}")

        self._try_trigger_callback(task_id, {"success": False, "error": error_message})

    def cancel_task(self, task_id: str, error_message: str = "任务被取消") -> None:
        """标记任务取消并触发一次终态回调。"""
        if self.repository.read_task(task_id) is None:
            return

        def updater(rec: dict[str, Any]) -> None:
            rec.update(
                {
                    "status": TaskStatus.CANCELLED.value,
                    "error": error_message,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            )

        if self.repository.update_task(task_id, updater):
            self._try_trigger_callback(
                task_id,
                {"success": False, "status": "cancelled", "error": error_message},
            )

    def _try_trigger_callback(self, task_id: str, result: dict[str, Any]) -> None:
        """尝试触发回调（HTTP 回调用唯一出口，避免同一任务重复通知）"""
        task = self.repository.read_task(task_id)
        if not task:
            return

        callback_url = task.get("callback_url")
        if not callback_url or task.get("callback_sent"):
            return

        claimed = False

        def mark_sent(rec: dict[str, Any]) -> None:
            nonlocal claimed
            if rec.get("callback_sent"):
                return
            claimed = True
            rec["callback_sent"] = True

        if not self.repository.update_task(task_id, mark_sent) or not claimed:
            return

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # 同步上下文（无运行中的事件循环）下退化为后台线程发送，
            # 避免 RuntimeError 冒泡到 complete_task / fail_task 调用方
            import threading

            def _run_in_thread() -> None:
                try:
                    asyncio.run(
                        self._trigger_callback_async(task_id, callback_url, result)
                    )
                except Exception as e:
                    error(f"回调触发失败: {task_id}, error={e}")

            threading.Thread(target=_run_in_thread, daemon=True).start()
            return

        task_ref = asyncio.create_task(
            self._trigger_callback_async(task_id, callback_url, result)
        )
        # 保留引用，避免任务被垃圾回收提前中断
        self._callback_tasks.add(task_ref)
        task_ref.add_done_callback(self._callback_tasks.discard)

    async def _trigger_callback_async(
        self,
        task_id: str,
        callback_url: str,
        result: dict[str, Any],
        *,
        ssl_verify: Any = True,
        ip_validator: IpValidator | None = None,
    ) -> None:
        """异步触发HTTP回调（将实际TCP连接固定到已验证IP，保留原始Host请求头与HTTPS SNI）"""
        try:
            pinned_target = await post_json_pinned(
                callback_url,
                {"task_id": task_id, **result},
                ssl_verify=ssl_verify,
                ip_validator=ip_validator,
            )
            debug(
                f"回调触发成功: {task_id} -> {pinned_target.original_url} "
                f"(pinned_ip={pinned_target.pinned_ip})"
            )
        except Exception as e:
            error(f"回调触发失败: {task_id}, error={e}")

    def _cleanup_workflow_cache(self, task_id: str, config: Any = None) -> None:
        """清理任务相关的工作流缓存"""
        try:
            cfg = config
            if cfg is None:
                cfg = self.repository.get_raw_config(task_id)
            if cfg is None:
                # 兼容 Redis / 进程重启场景：回退到任务记录中的 config
                task = self.repository.read_task(task_id)
                if task:
                    cfg = task.get("config")
            if cfg is None:
                return

            # 键中包含 task_id，天然按任务隔离，无需再扫描其他任务配置
            key = self._workflow_key(cfg, task_id=task_id)
            if key and self.workflow_registry.get(key):
                self.workflow_registry.pop(key)
                debug(f"清理工作流缓存: {key}")
        except Exception as e:
            error(f"清理工作流缓存失败: {e}")

    def update_task_status(self, task_id: str, status: TaskStatus) -> bool:
        """
        更新任务状态

        Args:
            task_id: 任务ID
            status: 新状态

        Returns:
            是否成功
        """

        def updater(rec: dict[str, Any]) -> None:
            rec.update(
                {
                    "status": status.value if hasattr(status, "value") else status,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )

        updated = self.repository.update_task(task_id, updater)
        if not updated:
            warning(f"更新状态时未找到任务: {task_id}")
        return updated

    # ==================== 工作流管理 ====================
    def get_workflow(
        self, script_id: str, task_id: str, config: Any | None = None
    ) -> Any:
        """获取或创建工作流"""
        if task_id is not None and (config is None or isinstance(config, dict)):
            raw = self.repository.get_raw_config(task_id)
            if raw is None:
                # 兼容 Redis / 进程重启场景：回退到任务记录中的 config
                task = self.repository.read_task(task_id)
                if task:
                    raw = task.get("config")
            if raw is not None:
                config = raw

        # 与缓存清理共用同一套键算法，避免两处算法不一致导致清理失效
        key = self._workflow_key(config, task_id=task_id)

        pipeline = self.workflow_registry.get(key)
        if pipeline is not None:
            debug(f"从缓存获取工作流: {key}")
            return pipeline

        try:
            if self.pipeline_factory is not None:
                # 兼容旧签名：pipeline_factory(task_id, config)
                pipeline = self.pipeline_factory(task_id, config)
            elif self.workflow_factory is not None:
                pipeline = self.workflow_factory(script_id, task_id, config)
            else:
                raise RuntimeError("未装配工作流工厂，请通过 workflow_factory 注入实现")
            info(f"创建新工作流: {key}")
        except Exception as e:
            error(f"创建工作流失败: {e}")
            raise

        self.workflow_registry.put(key, pipeline)
        return pipeline

    # ==================== 工具方法 ====================
    def list_tasks(self) -> list[str]:
        """获取所有任务ID"""
        return self.repository.list_task_ids()

    def delete_task(self, task_id: str, cleanup_workflow: bool = True) -> bool:
        """删除任务"""
        # 删除后无法再从仓库读取配置，需先取出用于工作流缓存清理
        cfg = None
        if cleanup_workflow:
            cfg = self.repository.get_raw_config(task_id)
            if cfg is None:
                task = self.repository.read_task(task_id)
                if task:
                    cfg = task.get("config")

        if not self.repository.delete_task(task_id):
            return False

        if cleanup_workflow:
            self._cleanup_workflow_cache(task_id, cfg)

        return True

    def get_metrics(self) -> dict[str, int]:
        """获取任务统计指标"""
        with self._lock:
            return dict(self._metrics)

    def set_callback(self, task_id: str, callback_url: str) -> bool:
        """设置任务回调URL"""
        callback_url = validate_callback_url(callback_url)

        def updater(rec: dict[str, Any]) -> None:
            rec.setdefault("callbacks", [])
            rec["callbacks"] = [callback_url]
            rec["callback_url"] = callback_url
            rec["updated_at"] = datetime.now(timezone.utc).isoformat()

        updated = self.repository.update_task(task_id, updater)
        if updated:
            info(f"设置任务回调: {task_id} -> {callback_url}")
        return updated

    def export_task_snapshot(self, task_id: str) -> dict[str, Any] | None:
        """导出任务快照"""
        return self.repository.read_task(task_id)

    def import_task_snapshot(self, snapshot: dict[str, Any]) -> str:
        """导入任务快照"""
        return self.repository.import_snapshot(snapshot)

    def shutdown(self, close_pipelines: bool = True) -> None:
        """关闭服务"""
        cache_size = self.workflow_registry.shutdown(close_workflows=close_pipelines)
        info(f"关闭 TaskLifecycleService，清理 {cache_size} 个工作流缓存")
