"""跨组件契约回归：NeoFlow 派发 → NeoTask 适配层 → PenShot 契约。"""

from __future__ import annotations

from typing import Any

from neotask import HelpenXContractAdapter, TaskPool, TaskPoolConfig

from penshot.core.contracts.penshot import build_penshot_task_input
from penshot.core.validation import validate_contract


def _neoflow_dispatch(task_input: dict[str, Any]) -> dict[str, Any]:
    """构造与 NeoFlow buildDispatch 一致的 0.4.0 派发文档。"""
    capabilities = [{"capability_type": "storyboard.generation", "optional": False}]
    owner = {
        "worker_id": "worker-001",
        "worker_instance_id": "worker-instance-001",
        "neotask_instance_id": "neotask-001",
    }
    created_at = "2026-12-19T10:00:00Z"
    expires_at = "2026-12-19T10:05:00Z"
    return {
        "assignment": {
            "assignment_id": "assign-001",
            "contract_version": "0.4.0",
            "workflow_run_id": "run-001",
            "node_id": "node-plan-shots",
            "node_execution_id": "node-exec-001",
            "task_id": "task-001",
            "execution_id": "exec-001",
            "agent_id": "penshot",
            "agent_version": "1.0.0",
            "capability_requirements": capabilities,
            "target": owner,
            "lease": {
                "lease_id": "lease-001",
                "assignment_id": "assign-001",
                "fencing_token": 1,
                "lease_status": "ACTIVE",
                "owner": owner,
                "issued_at": created_at,
                "expires_at": expires_at,
                "renew_count": 0,
            },
            "priority": 50,
            "attempt": 1,
            "dispatched_at": created_at,
            "accept_deadline_at": "2026-12-19T10:00:30Z",
        },
        "task": {
            "task_id": "task-001",
            "contract_version": "0.4.0",
            "task_type": "storyboard.generation",
            "task_origin": "NEOFLOW",
            "workflow_id": "workflow-001",
            "workflow_run_id": "run-001",
            "node_id": "node-plan-shots",
            "task_input": task_input,
            "required_capabilities": capabilities,
            "priority": 50,
            "timeout_ms": 300000,
            "dispatch_id": "assign-001",
            "idempotency_key": "run-001:node-plan-shots:1",
            "created_at": created_at,
            "expires_at": expires_at,
        },
    }


async def test_neoflow_dispatch_roundtrip_through_neotask_adapter():
    """NeoFlow 派发文档经 0.4.0 Schema 校验后可被 NeoTask 适配层消费。"""
    task_input = build_penshot_task_input(
        script="第一场 夜晚 街道",
        script_id="script-001",
    )
    dispatch = _neoflow_dispatch(task_input)

    assert (
        validate_contract(dispatch, "assignment/assignment-dispatch.schema.json") == []
    )
    assert validate_contract(dispatch["task"], "task/task.schema.json") == []
    assert (
        validate_contract(task_input, "agent/penshot/penshot-task-input.schema.json")
        == []
    )

    async def handler(data: dict[str, Any]) -> dict[str, Any]:
        return {"accepted_script": data.get("script"), "success": True}

    config = TaskPoolConfig.memory()
    config.max_retries = 0
    config.retry_delay = 0
    pool = TaskPool(handler, config=config)
    pool.start()
    try:
        adapter = HelpenXContractAdapter(pool)
        task_id = adapter.submit_task(dispatch["task"])
        assert task_id == "task-001"
        assert adapter.submit_task(dispatch["task"]) == task_id

        await pool.wait_all_async([task_id], timeout=10)

        contract_task = adapter.get_contract_task(task_id)
        assert contract_task is not None
        assert contract_task["task_origin"] == "NEOFLOW"
        assert contract_task["task_input"] == task_input
        assert validate_contract(contract_task, "task/task.schema.json") == []

        state = adapter.get_task_state(task_id)
        assert state is not None
        assert state["task_origin"] == "NEOFLOW"
        assert state["task_status"] == "SUCCEEDED"
        assert validate_contract(state, "task/task-state.schema.json") == []

        execution = adapter.get_execution_result(task_id)
        assert execution is not None
        assert execution["result_status"] == "SUCCEEDED"
        assert (
            validate_contract(execution, "execution/execution-result.schema.json") == []
        )
    finally:
        pool.shutdown()
