# 执行领域 Schema 字段说明

> 领域：`execution`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`execution-spec.md`](../../specs/execution/execution-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/execution/` 存放 HelpenX Shared Contracts 的执行领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `execution-cancellation.schema.json` | 执行取消 | 针对执行实例的取消请求或取消响应。 | `https://contracts.helpenx.com/schemas/execution/execution-cancellation.schema.json` |
| `execution-context.schema.json` | 执行上下文 | 执行智能体任务所需的标准化上下文。 | `https://contracts.helpenx.com/schemas/execution/execution-context.schema.json` |
| `execution-progress.schema.json` | 执行进度 | 运行中执行实例的观测进度信息。 | `https://contracts.helpenx.com/schemas/execution/execution-progress.schema.json` |
| `execution-request.schema.json` | 执行请求 | 在执行运行时中执行智能体任务的请求。 | `https://contracts.helpenx.com/schemas/execution/execution-request.schema.json` |
| `execution-result.schema.json` | 执行结果 | 针对一次具体执行尝试上报的结果。 | `https://contracts.helpenx.com/schemas/execution/execution-result.schema.json` |
| `execution.schema.json` | 执行实例 | 逻辑任务的一次具体执行尝试。 | `https://contracts.helpenx.com/schemas/execution/execution.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `execution-cancellation.schema.json`

- **Schema 标题**：执行取消
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/execution/execution-cancellation.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`execution_id`, `task_id`, `cancellation_id`, `cancellation_status`, `requested_at`

**用途说明：** 针对执行实例的取消请求或取消响应。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `cancellation_id` | 一次执行取消请求的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `requested_by` | 发起状态转换请求的主体引用。 | `$ref`：`../common/actor-reference.schema.json` | 否 | 引用：`../common/actor-reference.schema.json` |
| `cancellation_status` | 取消请求当前的处理状态。 | `string` | 是 | 枚举：`REQUESTED`（已请求）；`ACCEPTED`（已接受）；`REJECTED`（已拒绝）；`COMPLETED`（已完成） |
| `reason` | 对当前状态、转换或处理原因的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `requested_at` | 执行或控制请求发起的时间。 | `string` | 是 | 格式：`date-time` |
| `updated_at` | 对象或记录最后更新时间。 | `string` | 否 | 格式：`date-time` |

### 3.2 `execution-context.schema.json`

- **Schema 标题**：执行上下文
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/execution/execution-context.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`workflow_id`, `workflow_run_id`, `node_id`, `task_id`, `execution_id`, `dispatch_id`, `worker_id`, `worker_instance_id`, `agent_id`, `agent_version`, `contract_version`

**用途说明：** 执行智能体任务所需的标准化上下文。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `node_id` | 工作流节点的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_version` | 执行该任务所使用的 Agent 版本。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `contract_version` | 发送数据所遵循的契约版本。 | `string` | 是 | 最小长度：`1`；最大长度：`32` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.3 `execution-progress.schema.json`

- **Schema 标题**：执行进度
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/execution/execution-progress.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`execution_id`, `task_id`, `updated_at`

**用途说明：** 运行中执行实例的观测进度信息。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `progress_percent` | 当前执行进度的百分比数值。 | `number` | 否 | 最小值：`0`；最大值：`100` |
| `progress_stage` | 当前执行所处阶段的简短标识或名称。 | `string` | 否 | 最大长度：`128` |
| `progress_message` | 面向调用方展示的进度说明。 | `string` | 否 | 最大长度：`2048` |
| `updated_at` | 对象或记录最后更新时间。 | `string` | 是 | 格式：`date-time` |
| `sequence` | 同一主体或消息流中的序列号，用于识别重复或顺序。 | `integer` | 否 | 最小值：`0` |

### 3.4 `execution-request.schema.json`

- **Schema 标题**：执行请求
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/execution/execution-request.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`execution_id`, `task_id`, `dispatch_id`, `agent_id`, `agent_version`, `task_type`, `task_input`, `execution_context`, `timeout_ms`, `requested_at`

**用途说明：** 在执行运行时中执行智能体任务的请求。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_version` | 执行该任务所使用的 Agent 版本。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `task_type` | 任务的逻辑类型，用于识别任务输入和处理语义。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `task_input` | 智能体执行的输入载荷。 | `object` | 是 | 允许额外属性；Schema 描述：智能体执行的输入载荷。 |
| `execution_context` | 供 Agent Runtime 执行期间使用的标准上下文。 | `$ref`：`./execution-context.schema.json` | 是 | 引用：`./execution-context.schema.json` |
| `timeout_ms` | 执行或处理允许使用的超时时间，单位为毫秒。 | `integer` | 是 | 最小值：`1` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |
| `requested_at` | 执行或控制请求发起的时间。 | `string` | 是 | 格式：`date-time` |

### 3.5 `execution-result.schema.json`

- **Schema 标题**：执行结果
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/execution/execution-result.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`execution_id`, `task_id`, `result_status`, `reported_at`

**用途说明：** 针对一次具体执行尝试上报的结果。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `result_status` | 本次执行结果的成功或失败状态。 | `string` | 是 | 枚举：`SUCCEEDED`（成功）；`FAILED`（失败） |
| `result_data` | 任务专属结果载荷。 | `object` | 否 | 允许额外属性；Schema 描述：任务专属结果载荷。 |
| `error` | 执行失败信息。统一错误契约后续将替代该临时结构。 | `object` | 否 | 不允许未声明属性；Schema 描述：执行失败信息。统一错误契约后续将替代该临时结构。 |
| `error.error_code` | 稳定、可机器识别的错误代码。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `error.error_message` | 用于表达错误消息的信息。 | `string` | 是 | 最大长度：`4096` |
| `error.retryable` | 表示该错误是否可能通过后续重试缓解，不表示必须重试。 | `boolean` | 是 | 未额外声明字段级约束 |
| `artifacts` | 输出产物引用。资源契约后续将标准化该结构。 | 数组，元素类型 `object` | 否 | Schema 描述：输出产物引用。资源契约后续将标准化该结构。 |
| `artifacts[].resource_id` | 资源的稳定标识，不代表资源位置或访问权限。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `artifacts[].resource_type` | 资源的逻辑类别。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `artifacts[].uri` | 资源或产物的 URI 地址。 | `string` | 否 | 格式：`uri` |
| `artifacts[].mime_type` | 产物内容对应的媒体类型。 | `string` | 否 | 最大长度：`128` |
| `artifacts[].size_bytes` | 资源内容大小，单位为字节。 | `integer` | 否 | 最小值：`0` |
| `started_at` | 执行或操作实际开始的时间。 | `string` | 否 | 格式：`date-time` |
| `finished_at` | 执行或操作结束的时间。 | `string` | 否 | 格式：`date-time` |
| `reported_at` | 用于表达上报时间的信息。 | `string` | 是 | 格式：`date-time` |

### 3.6 `execution.schema.json`

- **Schema 标题**：执行实例
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/execution/execution.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`execution_id`, `task_id`, `dispatch_id`, `worker_id`, `worker_instance_id`, `agent_id`, `agent_version`, `execution_status`, `attempt`, `created_at`, `timeout_ms`

**用途说明：** 逻辑任务的一次具体执行尝试。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_version` | 执行该任务所使用的 Agent 版本。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `execution_status` | 一次实际执行当前所处的生命周期状态。 | `string` | 是 | 枚举：`CREATED`（已创建）；`QUEUED`（排队中）；`STARTING`（启动中）；`RUNNING`（运行中）；`WAITING`（等待人工或外部信号）；`PAUSED`（控制面暂停）；`SUCCEEDED`（成功）；`FAILED`（失败）；`CANCELLED`（已取消）；`TIMED_OUT`（已超时）；`REJECTED`（已拒绝） |
| `attempt` | 当前执行尝试的序号。 | `integer` | 是 | 最小值：`1` |
| `created_at` | 对象或记录创建时间。 | `string` | 是 | 格式：`date-time` |
| `started_at` | 执行或操作实际开始的时间。 | `string` | 否 | 格式：`date-time` |
| `finished_at` | 执行或操作结束的时间。 | `string` | 否 | 格式：`date-time` |
| `timeout_ms` | 执行或处理允许使用的超时时间，单位为毫秒。 | `integer` | 是 | 最小值：`1` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `execution-cancellation.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `execution-cancellation.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `execution-cancellation.schema.json` | `properties.cancellation_id` | `../common/identifier.schema.json` |
| `execution-cancellation.schema.json` | `properties.requested_by` | `../common/actor-reference.schema.json` |
| `execution-context.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.workflow_run_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.node_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `execution-context.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `execution-progress.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `execution-progress.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `execution-request.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `execution-request.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `execution-request.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `execution-request.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `execution-request.schema.json` | `properties.execution_context` | `./execution-context.schema.json` |
| `execution-request.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `execution-result.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `execution-result.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `execution-result.schema.json` | `properties.artifacts.items.properties.resource_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `execution.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/execution/execution-spec.md`](../../specs/execution/execution-spec.md)：执行领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
