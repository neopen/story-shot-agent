# 控制领域 Schema 字段说明

> 领域：`control`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`control-spec.md`](../../specs/control/control-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/control/` 存放 HelpenX Shared Contracts 的控制领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `control-acknowledgement.schema.json` | 控制确认 | 对控制命令的确认。 | `https://contracts.helpenx.com/schemas/control/control-acknowledgement.schema.json` |
| `control-request.schema.json` | 控制请求 | 与传输方式无关的控制命令请求。 | `https://contracts.helpenx.com/schemas/control/control-request.schema.json` |
| `control-result.schema.json` | 控制结果 | 控制命令的最终处理结果。 | `https://contracts.helpenx.com/schemas/control/control-result.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `control-acknowledgement.schema.json`

- **Schema 标题**：控制确认
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/control/control-acknowledgement.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`acknowledgement_id`, `control_id`, `subject_type`, `subject_id`, `acknowledgement_status`, `acknowledged_at`

**用途说明：** 对控制命令的确认。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `acknowledgement_id` | 心跳确认消息的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `control_id` | 一次控制操作的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER_INSTANCE`（Worker 实例主体）；`TASK_SCHEDULE`（任务调度） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `acknowledgement_status` | 接收方对心跳处理结果的确认状态。 | `string` | 是 | 枚举：`ACCEPTED`（已接受）；`REJECTED`（已拒绝） |
| `rejection_code` | 标准化的拒绝原因代码。 | `string` | 否 | 枚举：`INVALID_COMMAND`（含义以领域规范为准）；`UNSUPPORTED_COMMAND`（含义以领域规范为准）；`INVALID_TARGET`（含义以领域规范为准）；`TARGET_NOT_FOUND`（含义以领域规范为准）；`INVALID_STATE`（含义以领域规范为准）；`POLICY_REJECTED`（被策略拒绝）；`DUPLICATE_CONFLICT`（重复请求内容冲突）；`UNAVAILABLE`（不可用）；`INTERNAL_ERROR`（内部处理错误） |
| `rejection_message` | 对拒绝原因的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `acknowledged_at` | 接收方生成确认结果的时间。 | `string` | 是 | 格式：`date-time` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.2 `control-request.schema.json`

- **Schema 标题**：控制请求
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/control/control-request.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`control_id`, `contract_version`, `command_type`, `target`, `requested_at`, `idempotency_key`

**用途说明：** 与传输方式无关的控制命令请求。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `control_id` | 一次控制操作的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `contract_version` | 发送数据所遵循的契约版本。 | `string` | 是 | 最小长度：`1` |
| `command_type` | 控制命令的类型。 | `string` | 是 | 枚举：`CANCEL`（取消目标）；`PAUSE`（暂停并进入 PAUSED）；`RESUME`（恢复暂停目标）；`RETRY`（重试失败任务）；`DRAIN`（Worker 停止接收新工作）；`STOP`（受控停止）。历史稳定值，按命名基线第 8 条保留 |
| `target` | 控制操作所针对的目标对象。 | `object` | 是 | 不允许未声明属性 |
| `target.subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER_INSTANCE`（Worker 实例主体）；`TASK_SCHEDULE`（任务调度） |
| `target.subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `target.workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `target.workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `target.node_id` | 工作流节点的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `target.task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `target.execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `target.worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `target.worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `requested_by` | 发起状态转换请求的主体引用。 | `$ref`：`../common/actor-reference.schema.json` | 否 | 引用：`../common/actor-reference.schema.json` |
| `reason` | 对当前状态、转换或处理原因的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `parameters` | 能力或操作相关的参数定义。 | `object` | 否 | 未额外声明字段级约束 |
| `requested_at` | 执行或控制请求发起的时间。 | `string` | 是 | 格式：`date-time` |
| `idempotency_key` | 用于识别重复请求并实现幂等处理的键。 | `string` | 是 | 最小长度：`1`；最大长度：`256` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.3 `control-result.schema.json`

- **Schema 标题**：控制结果
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/control/control-result.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`control_id`, `subject_type`, `subject_id`, `result_status`, `completed_at`

**用途说明：** 控制命令的最终处理结果。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `control_id` | 一次控制操作的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER_INSTANCE`（Worker 实例主体）；`TASK_SCHEDULE`（任务调度） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `result_status` | 本次执行结果的成功或失败状态。 | `string` | 是 | 枚举：`COMPLETED`（已完成）；`FAILED`（失败）；`NOT_APPLICABLE`（含义以领域规范为准） |
| `result_message` | 操作结果的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `result_data` | 由具体任务类型定义的业务结果数据。 | `object` | 否 | 未额外声明字段级约束 |
| `completed_at` | 用于表达 completed at 的信息。 | `string` | 是 | 格式：`date-time` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `control-acknowledgement.schema.json` | `properties.acknowledgement_id` | `../common/identifier.schema.json` |
| `control-acknowledgement.schema.json` | `properties.control_id` | `../common/identifier.schema.json` |
| `control-acknowledgement.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `control-acknowledgement.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `control-request.schema.json` | `properties.control_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.subject_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.workflow_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.workflow_run_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.node_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.task_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.execution_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.worker_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.target.properties.worker_instance_id` | `../common/identifier.schema.json` |
| `control-request.schema.json` | `properties.requested_by` | `../common/actor-reference.schema.json` |
| `control-request.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `control-result.schema.json` | `properties.control_id` | `../common/identifier.schema.json` |
| `control-result.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `control-result.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/control/control-spec.md`](../../specs/control/control-spec.md)：控制领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
