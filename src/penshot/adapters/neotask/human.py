"""NeoTask 人工审批适配器。

用 NeoTask 原生信号机制实现工作流暂停/恢复：

1. 节点首次请求审批时，``wait_for_signal_sync`` 把任务置为 ``waiting`` 并
   释放 worker 槽位，随后抛出 ``TaskSuspended``；
2. 本适配器把 ``TaskSuspended`` 转换为领域内的 ``HumanApprovalRequired``；
3. 外部通过 ``pool.signal(task_id, payload)`` 提交审批结果后，任务重新入队，
   节点重新执行并直接拿到 payload。

等待期间会把审批上下文写入 NeoTask checkpoint，供 REST/控制台查询。
控制台场景由 ``ConsoleApprovalBridge`` 负责：暂停后工作流已经离开 Worker
线程，无法再原地阻塞读输入，因此改由独立守护线程提示并采集决策，再通过
``pool.signal`` 送回任务。
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from typing import Any, ClassVar

from neotask import save_checkpoint_sync, wait_for_signal_sync
from neotask.contracts import (
    build_human_interaction as _build_human_interaction,
)
from neotask.contracts import (
    build_human_interaction_submission as _build_human_interaction_submission,
)
from neotask.core.signal import TaskSuspended

from penshot.core.contracts.penshot import PENSHOT_AGENT_ID
from penshot.engine.ports.human import HumanApprovalRequired
from penshot.logger import info, warning
from penshot.utils.console_input import read_console_line

#: 人工审批使用的稳定等待键，外部 signal 不区分具体阶段
APPROVAL_SIGNAL = "human_approval"

#: 审批上下文在 NeoTask checkpoint 中的类型标记
APPROVAL_CHECKPOINT_TYPE = "human_approval"

#: 启动恢复探测信号键：用于触发等待审批任务从检查点重新执行，
#: 不是真实审批决策，端口收到后必须继续等待人工信号。
APPROVAL_RESUME_PROBE_KEY = "__penshot_resume__"

#: 人工审批等待的兜底超时时间（秒），超时后自动按 CONTINUE 继续流程
DEFAULT_APPROVAL_TIMEOUT_SECONDS: float = 300.0


def build_approval_resume_probe() -> dict[str, bool]:
    """构造用于重启恢复的探测信号。"""
    return {APPROVAL_RESUME_PROBE_KEY: True}


def is_approval_resume_probe(payload: Any) -> bool:
    """判断信号是否为启动恢复探测信号。"""
    return isinstance(payload, dict) and payload.get(APPROVAL_RESUME_PROBE_KEY) is True


def build_approval_interaction(context: dict[str, Any]) -> dict[str, Any]:
    """把 PenShot 审批上下文映射为共享契约 HumanInteraction。"""
    task_id = str(context.get("task_id") or "task")
    interaction_id = str(
        context.get("interaction_id")
        or context.get("intervention_id")
        or f"hi-{task_id}"
    )
    execution_id = str(context.get("execution_id") or f"execution-{task_id}")
    assignment_id = str(context.get("assignment_id") or task_id)
    parts = ["PenShot 工作流等待人工审批"]
    if context.get("stage"):
        parts.append(f"当前阶段: {context['stage']}")
    if context.get("audit_status"):
        parts.append(f"审计状态: {context['audit_status']}")
    if context.get("continuity_issues"):
        parts.append(f"连续性问题: {context['continuity_issues']} 个")
    prompt = "；".join(parts)
    interaction = _build_human_interaction(
        interaction_id=interaction_id,
        execution_id=execution_id,
        assignment_id=assignment_id,
        prompt=prompt,
        interaction_type="APPROVAL",
        deadline_at=context.get("deadline_at"),
        requested_by={"actor_id": PENSHOT_AGENT_ID, "actor_type": "AGENT"},
        trace_context=(
            context.get("trace_context")
            if isinstance(context.get("trace_context"), dict)
            else None
        ),
    )
    if context.get("requested_at"):
        interaction["requested_at"] = str(context["requested_at"])
    return interaction


def build_approval_submission(
    interaction_id: str,
    payload: dict[str, Any],
    *,
    submitted_by: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把审批决策载荷封装为共享契约 HumanInteractionSubmission。"""
    return _build_human_interaction_submission(
        interaction_id=interaction_id,
        submission_id=f"submission-{uuid.uuid4().hex[:12]}",
        submission_type="APPROVAL",
        payload=dict(payload),
        submitted_by=submitted_by,
    )


def attach_approval_submission(
    payload: dict[str, Any],
    *,
    task_id: str,
    interaction: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """给审批信号载荷附上规范 Submission，保持原有业务字段不变。"""
    if isinstance(interaction, dict) and interaction.get("interaction_id"):
        interaction_id = str(interaction["interaction_id"])
    else:
        interaction_id = str(
            build_approval_interaction({**(context or {}), "task_id": task_id})[
                "interaction_id"
            ]
        )
    base_payload = {
        key: value
        for key, value in payload.items()
        if key != "human_interaction_submission"
    }
    payload["human_interaction_submission"] = build_approval_submission(
        interaction_id, base_payload
    )
    return payload


class ConsoleApprovalBridge:
    """把暂停等待的人工审批桥接到控制台输入。

    任务进入 waiting 后会在控制台打印待审批上下文与选项；操作者输入选项编号
    后，本类调用注入的 ``signal_func`` 把决策送回任务，任务随即重新入队。
    """

    #: 控制台选项 -> 领域决策
    VALID_DECISIONS: ClassVar[dict[str, str]] = {
        "1": "CONTINUE",
        "2": "APPROVE",
        "3": "RETRY",
        "4": "REPAIR",
        "5": "ESCALATE",
        "6": "ABORT",
        "7": "EDIT_ASSET",
    }

    #: 控制台选项说明（与 VALID_DECISIONS 一一对应）
    OPTIONS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("1", "继续流程（默认）"),
        ("2", "批准通过"),
        ("3", "重新开始"),
        ("4", "修复问题"),
        ("5", "升级处理"),
        ("6", "中止流程"),
        ("7", "编辑资产提示词"),
    )

    #: 等待任务进入 waiting 的最长时间（秒）
    WAIT_FOR_SUSPEND_SECONDS: ClassVar[float] = 10.0

    def __init__(
        self,
        signal_func: Any,
        status_func: Any = None,
        wait_timeout: float | None = None,
        *,
        pending_func: Any = None,
        enable_console: bool = True,
    ) -> None:
        """
        Args:
            signal_func: ``signal(task_id, payload) -> bool``，用于唤醒等待中的任务
            status_func: 可选的 ``status(task_id) -> ProcessingStatus | str``，
                用于在展示提示或提交输入前确认任务状态
            wait_timeout: 等待任务从运行态进入 waiting 的最长秒数
            pending_func: 可选的 ``get_pending_approval(task_id)``，用于超时前核对干预标识
            enable_console: 是否启用控制台输入采集线程（纯超时调度场景可关闭）
        """
        self._signal = signal_func
        self._status = status_func
        self._pending_lookup = pending_func
        self._console_enabled = enable_console
        self._wait_timeout = (
            self.WAIT_FOR_SUSPEND_SECONDS if wait_timeout is None else wait_timeout
        )
        self._pending: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._timers: dict[str, tuple[object, threading.Timer]] = {}
        self._timer_lock = threading.Lock()
        self._stopped = False

    def _task_phase(self, task_id: str) -> str:
        """查询任务所处阶段：waiting / terminal / running / unknown。

        ``register`` 发生在任务真正进入 waiting 之前，此时状态仍是 running，
        因此不能据此判定“任务已离开等待审批”而跳过提示。
        """
        if self._status is None:
            return "unknown"
        try:
            result = self._status(task_id)
        except Exception:
            return "unknown"
        status = getattr(result, "status", result)
        if status is None:
            return "terminal"
        value = str(getattr(status, "value", status)).upper()
        if value == "WAITING":
            return "waiting"
        if value in {
            "SUCCEEDED",
            "FAILED",
            "CANCELLED",
            "NOT_FOUND",
            "TIMEOUT",
            "TIMED_OUT",
        }:
            return "terminal"
        return "running"

    def _wait_for_waiting(self, task_id: str) -> str:
        """在提示前短暂等待任务进入 waiting；超时仍运行的按原行为继续提示。"""
        deadline = time.monotonic() + max(0.0, self._wait_timeout)
        phase = self._task_phase(task_id)
        while phase == "running" and not self._stopped:
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)
            phase = self._task_phase(task_id)
        return phase

    # ==================== 对外接口 ====================

    def register(self, task_id: str, context: dict[str, Any]) -> None:
        """登记一个待审批任务并确保采集线程已启动"""
        if not self._console_enabled or not task_id or self._stopped:
            return
        self._pending.put((task_id, dict(context or {})))
        self._ensure_thread()

    def stop(self) -> None:
        """停止采集线程与超时定时器（服务关闭时调用）"""
        self._stopped = True
        with self._timer_lock:
            timers = list(self._timers.values())
            self._timers.clear()
        for _, timer in timers:
            timer.cancel()

    def schedule_timeout(
        self,
        task_id: str,
        context: dict[str, Any],
        timeout_seconds: float | None,
    ) -> None:
        """为等待审批的任务安排超时自动继续定时器。"""
        if (
            not task_id
            or self._stopped
            or timeout_seconds is None
            or timeout_seconds <= 0
        ):
            return
        token = object()
        timer = threading.Timer(
            timeout_seconds,
            self._fire_timeout,
            args=(task_id, dict(context or {}), token),
        )
        timer.daemon = True
        with self._timer_lock:
            previous = self._timers.pop(task_id, None)
            if previous is not None:
                previous[1].cancel()
            self._timers[task_id] = (token, timer)
        timer.start()

    def cancel_timeout(self, task_id: str) -> None:
        """取消任务尚未触发的审批超时定时器。"""
        if not task_id:
            return
        with self._timer_lock:
            previous = self._timers.pop(task_id, None)
        if previous is not None:
            previous[1].cancel()

    def _fire_timeout(
        self,
        task_id: str,
        context: dict[str, Any],
        token: object,
    ) -> None:
        """审批等待超时：发送 CONTINUE 决策，避免任务永久等待。"""
        with self._timer_lock:
            current = self._timers.get(task_id)
            if current is None or current[0] is not token:
                return
            self._timers.pop(task_id, None)
        if self._stopped or self._task_phase(task_id) == "terminal":
            return
        if self._pending_lookup is not None:
            try:
                pending = self._pending_lookup(task_id)
            except Exception:
                pending = None
            if isinstance(pending, dict):
                pending_context = pending.get("context")
                pending_context = (
                    pending_context if isinstance(pending_context, dict) else {}
                )
                expected = context.get("intervention_id")
                current_intervention = pending_context.get("intervention_id")
                if (
                    expected
                    and current_intervention
                    and expected != current_intervention
                ):
                    return
        payload = self._build_signal_payload(
            task_id,
            "CONTINUE",
            "AUTO_CONTINUE",
            context,
            source="timeout",
            extra={
                "timeout": True,
                "auto_decision": True,
                "reason": "human_intervention_timeout",
            },
        )
        if self._send_payload_with_retry(
            task_id,
            payload,
            failure_label="人工审批超时默认继续发送失败",
        ):
            info(f"任务 {task_id} 人工审批等待超时，已按默认继续处理")
        else:
            warning(f"任务 {task_id} 人工审批等待超时，默认继续信号发送失败")

    # ==================== 内部实现 ====================

    def _ensure_thread(self) -> None:
        """惰性启动守护线程，避免无人工审批时占用控制台"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._run,
                name="penshot-console-approval",
                daemon=True,
            )
            self._thread.start()

    def _run(self) -> None:
        """循环消费待审批任务：打印上下文 -> 读取一行输入 -> 发送信号"""
        while not self._stopped:
            try:
                task_id, context = self._pending.get(timeout=0.5)
            except queue.Empty:
                continue
            if self._stopped:
                return
            phase = self._wait_for_waiting(task_id)
            if phase == "terminal":
                # 任务已结束或超时；不再展示过期审批提示。
                info(f"任务 {task_id} 已结束或超时，跳过控制台审批提示")
                continue

            self._print_prompt(task_id, context)
            try:
                line = read_console_line()
            except Exception as exc:  # 输入流异常时不再阻塞后续审批
                warning(f"控制台人工审批读取失败，请改用 REST 审批: {exc}")
                self._stopped = True
                return

            if not line:
                # EOF（服务由非交互方式启动）：关闭控制台通道，避免空转
                warning(
                    "控制台输入不可用，人工审批请改用 "
                    "GET/POST /api/v1/task/{task_id}/approval 接口"
                )
                self._stopped = True
                return

            decision, raw_input = self._parse_input(line)
            if self._task_phase(task_id) == "terminal":
                warning(
                    f"任务 {task_id} 已超时或离开等待审批，"
                    f"本次控制台输入 {decision} 已忽略"
                )
                continue
            accepted = self._signal_with_retry(task_id, decision, raw_input, context)
            if accepted:
                info(f"控制台人工审批已提交: task_id={task_id}, decision={decision}")
            else:
                warning(
                    f"任务 {task_id} 已不在等待审批（可能已由接口审批），"
                    f"本次控制台输入 {decision} 已忽略"
                )

    def _build_signal_payload(
        self,
        task_id: str,
        decision: str,
        raw_input: str,
        context: dict[str, Any] | None,
        *,
        source: str = "console",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "decision": decision,
            "raw_input": raw_input,
            "source": source,
        }
        if extra:
            payload.update(extra)
        attach_approval_submission(
            payload,
            task_id=task_id,
            context=context or {"task_id": task_id},
        )
        return payload

    def _signal_with_retry(
        self,
        task_id: str,
        decision: str,
        raw_input: str,
        context: dict[str, Any] | None = None,
        attempts: int = 20,
    ) -> bool:
        """把决策送回任务；任务尚未真正进入 waiting 时短暂重试

        操作者可能抢在任务转为 waiting 之前输入，此时 ``signal`` 会被拒绝，
        需要等任务状态落定后重试；仅在任务明确超时/结束时提前放弃。
        """
        payload = self._build_signal_payload(
            task_id,
            decision,
            raw_input,
            context or {"task_id": task_id},
        )
        return self._send_payload_with_retry(
            task_id,
            payload,
            failure_label="控制台人工审批发送失败",
            attempts=attempts,
        )

    def _send_payload_with_retry(
        self,
        task_id: str,
        payload: dict[str, Any],
        *,
        failure_label: str,
        attempts: int = 20,
    ) -> bool:
        for attempt in range(attempts):
            if self._task_phase(task_id) == "terminal":
                return False
            try:
                if self._signal(task_id, payload):
                    return True
            except Exception as exc:
                warning(f"{failure_label}: {exc}")
                return False
            if attempt < attempts - 1:
                time.sleep(0.1)
        return False

    def _print_prompt(self, task_id: str, context: dict[str, Any]) -> None:
        """打印待审批上下文与可选项"""
        try:
            print("\n" + "=" * 60)
            print("PenShot 人工介入 - 等待您的决策")
            print("=" * 60)
            print(f"任务ID: {task_id}")
            if context.get("script_id"):
                print(f"剧本ID: {context['script_id']}")
            if context.get("stage"):
                print(f"当前阶段: {context['stage']}")
            if context.get("audit_status"):
                print(f"审计状态: {context['audit_status']}")
            if context.get("continuity_issues"):
                print(f"连续性问题: {context['continuity_issues']}个")
            errors = context.get("error_messages") or []
            if errors:
                print("错误摘要:")
                for message in errors[-3:]:
                    print(f"  - {message}")
            assets = context.get("assets") or []
            if assets:
                print(f"可编辑资产: {len(assets)}个（选项 7）")

            print("\n请选择下一步操作:")
            for number, description in self.OPTIONS:
                print(f"  [{number}] {description}")
            print(
                "\n输入选项编号后回车（也可输入含义如 APPROVE/ABORT）；"
                "直接回车按默认继续: ",
                end="",
                flush=True,
            )
        except Exception:  # 控制台缺失不影响主流程，仍有 REST 审批通道
            pass

    @classmethod
    def _parse_input(cls, line: str) -> tuple[str, str]:
        """把控制台输入标准化为决策值"""
        raw_input = (line or "").strip()
        if not raw_input:
            return "CONTINUE", raw_input
        if raw_input in cls.VALID_DECISIONS:
            return cls.VALID_DECISIONS[raw_input], raw_input
        upper_input = raw_input.upper()
        valid_values = set(cls.VALID_DECISIONS.values())
        if upper_input in valid_values:
            return upper_input, raw_input
        warning(f"无法识别的审批输入: {raw_input}，按默认继续处理")
        return "CONTINUE", raw_input


class NeoTaskHumanDecisionPort:
    """通过 NeoTask 任务信号等待人工审批。"""

    def __init__(
        self,
        timeout: float | None = None,
        console_bridge: ConsoleApprovalBridge | None = None,
        signal_func: Any = None,
        status_func: Any = None,
    ) -> None:
        effective_timeout = timeout
        if effective_timeout is None or effective_timeout <= 0:
            effective_timeout = DEFAULT_APPROVAL_TIMEOUT_SECONDS
        self._timeout = float(effective_timeout)
        self._console_bridge = console_bridge
        if console_bridge is None and signal_func is not None:
            self._console_bridge = ConsoleApprovalBridge(
                signal_func,
                status_func=status_func,
                enable_console=False,
            )

    def _wait_for_signal(self, task_id: str, context: dict[str, Any]) -> Any:
        """等待审批信号；有超时调度器时由调度器超时后发 CONTINUE。"""
        bridge = self._console_bridge
        use_timeout_scheduler = bridge is not None
        native_timeout = None if use_timeout_scheduler else self._timeout
        try:
            payload = wait_for_signal_sync(APPROVAL_SIGNAL, native_timeout)
        except TaskSuspended as exc:
            if bridge is not None and task_id:
                bridge.schedule_timeout(task_id, context, self._timeout)
                bridge.register(task_id, context)
            raise HumanApprovalRequired(exc.signal) from None
        if bridge is not None and task_id:
            bridge.cancel_timeout(task_id)
        return payload

    def request_decision(self, context: dict[str, Any]) -> dict[str, Any]:
        """等待外部审批信号；首次调用会暂停任务，超时默认继续。"""
        interaction = build_approval_interaction(context)
        # 审批上下文与规范 HumanInteraction 写入 checkpoint，便于外部查询“在等什么”
        save_checkpoint_sync(
            {
                "type": APPROVAL_CHECKPOINT_TYPE,
                "signal": APPROVAL_SIGNAL,
                "context": context,
                "human_interaction": interaction,
            }
        )
        task_id = str(context.get("task_id") or "")
        info(
            "任务等待人工审批: "
            f"task_id={context.get('task_id')}, signal={APPROVAL_SIGNAL}"
        )
        payload = self._wait_for_signal(task_id, context)
        if is_approval_resume_probe(payload):
            # 重启恢复探测信号只用于让任务从 checkpoint 回到审批节点，
            # 消费后重新挂起等待真正的人工决策。
            info(f"任务 {task_id} 已从检查点恢复，重新等待人工审批")
            payload = self._wait_for_signal(task_id, context)
        if isinstance(payload, dict):
            return payload
        return {"decision": payload if payload else "CONTINUE"}


__all__ = [
    "APPROVAL_CHECKPOINT_TYPE",
    "APPROVAL_RESUME_PROBE_KEY",
    "APPROVAL_SIGNAL",
    "ConsoleApprovalBridge",
    "NeoTaskHumanDecisionPort",
    "attach_approval_submission",
    "build_approval_interaction",
    "build_approval_resume_probe",
    "build_approval_submission",
    "is_approval_resume_probe",
]
