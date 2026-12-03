# 任务领域 Schema 字段说明

> 领域：`task`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`task-spec.md`](../../specs/task/task-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/task/` 存放 HelpenX Shared Contracts 的任务领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `task-acceptance.schema.json` | 任务接受 | 任务派发的标准化接受响应。 | `https://contracts.helpenx.com/schemas/task/task-acceptance.schema.json` |
| `task-dispatch.schema.json` | 任务派发 | 将任务发送到执行节点的派发信封。 | `https://contracts.helpenx.com/schemas/task/task-dispatch.schema.json` |
| `task-rejection.schema.json` | 任务拒绝 | 任务派发的标准化拒绝响应。 | `https://contracts.helpenx.com/schemas/task/task-rejection.schema.json` |
| `task.schema.json` | 任务 | 派发到执行层的逻辑工作单元。 | `https://contracts.helpenx.com/schemas/task/task.schema.json` |
| `task-state.schema.json` | 任务状态 | A runtime snapshot or report of a logical task. | `https://contracts.helpenx.com/schemas/task/task-state.schema.json` |
| `cost-tracking.schema.json` | 成本明细 | Cost attribution data for a task or execution. | `https://contracts.helpenx.com/schemas/task/cost-tracking.schema.json` |
| `cost-summary.schema.json` | 成本汇总 | Aggregated cost data across tasks. | `https://contracts.helpenx.com/schemas/task/cost-summary.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `task-acceptance.schema.json`

- **Schema 标题**：任务接受
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/task/task-acceptance.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`task_id`, `dispatch_id`, `worker_id`, `accepted_at`, `execution_id`

**用途说明：** 任务派发的标准化接受响应。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `accepted_at` | 任务派发被接受的时间。 | `string` | 是 | 格式：`date-time` |
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.2 `task-dispatch.schema.json`

- **Schema 标题**：任务派发
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/task/task-dispatch.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`dispatch_id`, `task`, `target_worker_id`, `dispatched_at`, `dispatch_attempt`

**用途说明：** 将任务发送到执行节点的派发信封。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task` | 用于表达任务的信息。 | `$ref`：`./task.schema.json` | 是 | 引用：`./task.schema.json` |
| `target_worker_id` | 本次派发指定的目标 Worker 标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `dispatched_at` | 用于表达派发时间的信息。 | `string` | 是 | 格式：`date-time` |
| `dispatch_deadline` | 本次派发请求允许被接受的截止时间。 | `string` | 否 | 格式：`date-time` |
| `dispatch_attempt` | 当前派发尝试的序号。 | `integer` | 是 | 最小值：`1` |

### 3.3 `task-rejection.schema.json`

- **Schema 标题**：任务拒绝
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/task/task-rejection.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`task_id`, `dispatch_id`, `worker_id`, `rejection_code`, `rejected_at`

**用途说明：** 任务派发的标准化拒绝响应。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `rejection_code` | 标准化的拒绝原因代码。 | `string` | 是 | 枚举：`INVALID_TASK`（任务结构或内容无效）；`UNSUPPORTED_TASK_TYPE`（不支持的任务类型）；`CAPABILITY_MISMATCH`（执行能力不匹配）；`WORKER_UNAVAILABLE`（Worker 当前不可用）；`CAPACITY_EXCEEDED`（执行容量已达到上限）；`DUPLICATE_CONFLICT`（重复请求内容冲突）；`TASK_EXPIRED`（任务已过期）；`POLICY_REJECTED`（被策略拒绝）；`INTERNAL_ERROR`（内部处理错误） |
| `rejection_message` | 对拒绝原因的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `rejected_at` | 任务派发被拒绝的时间。 | `string` | 是 | 格式：`date-time` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.4 `task.schema.json`

- **Schema 标题**：任务
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/task/task.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`task_id`, `contract_version`, `task_type`, `workflow_id`, `workflow_run_id`, `node_id`, `task_input`, `required_capabilities`, `priority`, `timeout_ms`, `dispatch_id`, `idempotency_key`, `created_at`

**用途说明：** 派发到执行层的逻辑工作单元。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `contract_version` | 发送数据所遵循的契约版本。 | `string` | 是 | 最小长度：`1`；最大长度：`32` |
| `task_type` | 任务的逻辑类型，用于识别任务输入和处理语义。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `node_id` | 工作流节点的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_input` | 任务专属输入载荷。其结构由任务类型定义。 | `object` | 是 | 允许额外属性；Schema 描述：任务专属输入载荷。其结构由任务类型定义。 |
| `required_capabilities` | 执行该任务所需的能力。 | 数组，元素引用 `../capability/capability-requirement.schema.json` | 是 | 元素唯一：`True`；Schema 描述：执行该任务所需的能力。 |
| `required_capabilities[]` | 数组中每个元素均遵循引用 Schema 的定义。 | `$ref`：`../capability/capability-requirement.schema.json` | 数组元素 |  |
| `priority` | 任务优先级数值，0 最高、100 最低。 | `integer` | 是 | 最小值：`0`；最大值：`100` |
| `parent_task_id` | 父任务标识，用于父子任务关联。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `timeout_ms` | 执行或处理允许使用的超时时间，单位为毫秒。 | `integer` | 是 | 最小值：`1` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `idempotency_key` | 用于识别重复请求并实现幂等处理的键。 | `string` | 是 | 最小长度：`1`；最大长度：`256` |
| `created_at` | 对象或记录创建时间。 | `string` | 是 | 格式：`date-time` |
| `expires_at` | 数据或请求失效的时间点。 | `string` | 否 | 格式：`date-time` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.5 `task-state.schema.json`

- **Schema 标题**：任务状态
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/task/task-state.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`task_id`, `contract_version`, `task_status`, `progress_percent`, `retry_count`, `checkpoint_version`, `created_at`

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `task_id` | 逻辑任务标识。 | `$ref`：`../common/identifier.schema.json` | 是 | |
| `contract_version` | 契约版本。 | `string` | 是 | 长度 1-32 |
| `task_status` | 任务运行时状态。 | `string` | 是 | `PENDING` / `RUNNING` / `WAITING` / `PAUSED` / `SUCCEEDED` / `FAILED` / `CANCELLED` / `SCHEDULED` |
| `priority` | 规范优先级，0 最高、100 最低。 | `integer` | 否 | 0-100 |
| `progress_percent` | 进度百分比。 | `number` | 是 | 0-100 |
| `progress_message` | 最近进度消息。 | `string` | 否 | ≤2048 |
| `retry_count` | 已重试次数。 | `integer` | 是 | ≥0 |
| `max_retries` | 最大重试次数。 | `integer` | 否 | ≥0 |
| `failure_reason` | 业务失败原因；`waiting_timeout` 表示等待超时。 | `string` | 否 | ≤512 |
| `checkpoint_version` | 最近 检查点 版本，0 表示无。 | `integer` | 是 | ≥0 |
| `parent_task_id` | 父任务标识。 | `$ref`：`../common/identifier.schema.json` | 否 | |
| `execution_id` | 关联执行实例。 | `$ref`：`../common/identifier.schema.json` | 否 | |
| `worker_id` / `worker_instance_id` / `node_id` | 执行实例信息。 | `$ref`：`../common/identifier.schema.json` | 否 | |
| `queue_wait_ms` / `duration_ms` | 排队与执行耗时（毫秒）。 | `number` | 否 | ≥0 |
| `created_at` / `started_at` / `completed_at` | 任务时间。 | `string` | `created_at` 必填 | `date-time`，UTC |
| `cost` | 成本明细。 | `$ref`：`./cost-tracking.schema.json` | 否 | |
| `trace_context` | 追踪上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | |

### 3.6 `cost-tracking.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `tokens_in` | integer ≥0 | 是 | 输入 token 数 |
| `tokens_out` | integer ≥0 | 是 | 输出 token 数 |
| `api_calls` | integer ≥0 | 是 | API 调用次数 |
| `estimated_cost` | number ≥0 | 是 | 估算费用 |
| `currency` | string | 否 | ISO 4217 三位大写币种 |

### 3.7 `cost-summary.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `task_count` | integer ≥0 | 是 | 参与统计的任务数 |
| `tasks_with_cost` | integer ≥0 | 是 | 上报过成本的任务数 |
| `tokens_in` / `tokens_out` / `api_calls` | integer ≥0 | 是 | 聚合计数 |
| `estimated_cost` | number ≥0 | 是 | 聚合费用 |
| `currency` | string 1-8 | 是 | 聚合币种；混合币种为 `MIXED` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `task-acceptance.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `task-acceptance.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `task-acceptance.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `task-acceptance.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `task-acceptance.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `task-dispatch.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `task-dispatch.schema.json` | `properties.task` | `./task.schema.json` |
| `task-dispatch.schema.json` | `properties.target_worker_id` | `../common/identifier.schema.json` |
| `task-rejection.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `task-rejection.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `task-rejection.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `task-rejection.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `task.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `task.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `task.schema.json` | `properties.workflow_run_id` | `../common/identifier.schema.json` |
| `task.schema.json` | `properties.node_id` | `../common/identifier.schema.json` |
| `task.schema.json` | `properties.required_capabilities.items` | `../capability/capability-requirement.schema.json` |
| `task.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `task.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `task.schema.json` | `properties.parent_task_id` | `../common/identifier.schema.json` |
| `task-state.schema.json` | `properties.cost` | `./cost-tracking.schema.json` |
| `task-state.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `task-state.schema.json` | `properties.task_id` 等标识字段 | `../common/identifier.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/task/task-spec.md`](../../specs/task/task-spec.md)：任务领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
