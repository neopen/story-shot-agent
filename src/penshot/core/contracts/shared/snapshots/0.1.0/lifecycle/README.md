# 生命周期领域 Schema 字段说明

> 领域：`lifecycle`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`lifecycle-spec.md`](../../specs/lifecycle/lifecycle-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/lifecycle/` 存放 HelpenX Shared Contracts 的生命周期领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `lifecycle-state.schema.json` | 生命周期状态 | HelpenX 实体生命周期状态的语言无关快照。 | `https://contracts.helpenx.com/schemas/lifecycle/lifecycle-state.schema.json` |
| `lifecycle-transition-event.schema.json` | 生命周期转换事件 | 记录已成功应用的生命周期状态转换的不可变事件。 | `https://contracts.helpenx.com/schemas/lifecycle/lifecycle-transition-event.schema.json` |
| `lifecycle-transition.schema.json` | 生命周期转换 | 描述预期生命周期状态转换的请求或记录。 | `https://contracts.helpenx.com/schemas/lifecycle/lifecycle-transition.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `lifecycle-state.schema.json`

- **Schema 标题**：生命周期状态
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/lifecycle/lifecycle-state.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`subject_type`, `subject_id`, `state`, `state_version`, `updated_at`, `owner`

**用途说明：** HelpenX 实体生命周期状态的语言无关快照。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW`（工作流定义）；`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER`（Worker 主体） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `state` | 生命周期对象当前或目标状态。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[A-Z][A-Z0-9_]*$` |
| `state_version` | 生命周期状态的单调递增版本。 | `integer` | 是 | 最小值：`1`；Schema 描述：生命周期状态的单调递增版本。 |
| `updated_at` | 对象或记录最后更新时间。 | `string` | 是 | 格式：`date-time` |
| `owner` | 负责该实体生命周期状态的权威项目。 | `string` | 是 | 枚举：`NEOFLOW`（NeoFlow（工作流控制面））；`NEOTASK`（NeoTask（任务执行服务））；Schema 描述：负责该实体生命周期状态的权威项目。 |
| `reason` | 对当前状态、转换或处理原因的补充说明。 | `string` | 否 | 最大长度：`2048` |

### 3.2 `lifecycle-transition-event.schema.json`

- **Schema 标题**：生命周期转换事件
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/lifecycle/lifecycle-transition-event.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`event_id`, `transition_id`, `subject_type`, `subject_id`, `from_state`, `to_state`, `state_version`, `owner`, `occurred_at`

**用途说明：** 记录已成功应用的生命周期状态转换的不可变事件。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `event_id` | 事件的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `transition_id` | 一次状态转换请求的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW`（工作流定义）；`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER`（Worker 主体） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `from_state` | 状态转换前的原状态。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[A-Z][A-Z0-9_]*$` |
| `to_state` | 状态转换请求或事件中的目标状态。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[A-Z][A-Z0-9_]*$` |
| `state_version` | 状态转换应用后的状态版本。 | `integer` | 是 | 最小值：`2`；Schema 描述：状态转换应用后的状态版本。 |
| `owner` | 负责该对象或状态权威管理的主体。 | `string` | 是 | 枚举：`NEOFLOW`（NeoFlow（工作流控制面））；`NEOTASK`（NeoTask（任务执行服务）） |
| `actor` | 执行或发起相关操作的参与主体引用。 | `$ref`：`../common/actor-reference.schema.json` | 否 | 引用：`../common/actor-reference.schema.json` |
| `occurred_at` | 事件或行为实际发生时间。 | `string` | 是 | 格式：`date-time` |
| `reason` | 对当前状态、转换或处理原因的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `correlation_id` | 用于关联同一业务处理上下文中的多个请求或消息。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |

### 3.3 `lifecycle-transition.schema.json`

- **Schema 标题**：生命周期转换
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/lifecycle/lifecycle-transition.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`transition_id`, `subject_type`, `subject_id`, `from_state`, `to_state`, `expected_state_version`, `requested_at`

**用途说明：** 描述预期生命周期状态转换的请求或记录。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `transition_id` | 一次状态转换请求的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW`（工作流定义）；`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER`（Worker 主体） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `from_state` | 状态转换前的原状态。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[A-Z][A-Z0-9_]*$` |
| `to_state` | 状态转换请求或事件中的目标状态。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[A-Z][A-Z0-9_]*$` |
| `expected_state_version` | 发起状态转换所依据的状态版本。 | `integer` | 是 | 最小值：`1`；Schema 描述：发起状态转换所依据的状态版本。 |
| `requested_by` | 发起状态转换请求的主体引用。 | `$ref`：`../common/actor-reference.schema.json` | 否 | 引用：`../common/actor-reference.schema.json` |
| `reason` | 对当前状态、转换或处理原因的补充说明。 | `string` | 否 | 最大长度：`2048` |
| `requested_at` | 执行或控制请求发起的时间。 | `string` | 是 | 格式：`date-time` |
| `correlation_id` | 用于关联同一业务处理上下文中的多个请求或消息。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `lifecycle-state.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `lifecycle-transition-event.schema.json` | `properties.event_id` | `../common/identifier.schema.json` |
| `lifecycle-transition-event.schema.json` | `properties.transition_id` | `../common/identifier.schema.json` |
| `lifecycle-transition-event.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `lifecycle-transition-event.schema.json` | `properties.actor` | `../common/actor-reference.schema.json` |
| `lifecycle-transition-event.schema.json` | `properties.correlation_id` | `../common/identifier.schema.json` |
| `lifecycle-transition.schema.json` | `properties.transition_id` | `../common/identifier.schema.json` |
| `lifecycle-transition.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `lifecycle-transition.schema.json` | `properties.requested_by` | `../common/actor-reference.schema.json` |
| `lifecycle-transition.schema.json` | `properties.correlation_id` | `../common/identifier.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/lifecycle/lifecycle-spec.md`](../../specs/lifecycle/lifecycle-spec.md)：生命周期领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
