# 错误领域 Schema 字段说明

> 领域：`error`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`error-spec.md`](../../specs/error/error-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/error/` 存放 HelpenX Shared Contracts 的错误领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `error-classification.schema.json` | 错误分类 | 定义标准错误分类、严重程度及错误重试属性。 | `https://contracts.helpenx.com/schemas/error/error-classification.schema.json` |
| `error-context.schema.json` | 错误上下文 | 描述错误发生时涉及的组件、操作及关联实体。 | `https://contracts.helpenx.com/schemas/error/error-context.schema.json` |
| `error.schema.json` | HelpenX 错误 | HelpenX 跨组件统一错误契约。 | `https://contracts.helpenx.com/schemas/error/error.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `error-classification.schema.json`

- **Schema 标题**：错误分类
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/error/error-classification.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`error_category`, `severity`, `retryable`

**用途说明：** 定义标准错误分类、严重程度及错误重试属性。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `error_category` | 错误的标准分类。 | `string` | 是 | 枚举：`VALIDATION`（校验错误）；`CONFIGURATION`（配置错误）；`AUTHENTICATION`（身份认证错误）；`AUTHORIZATION`（授权错误）；`RESOURCE`（资源主体）；`CAPABILITY`（能力相关错误）；`TIMEOUT`（超时错误）；`TRANSIENT`（暂时性错误）；`PERMANENT`（永久性错误）；`CANCELLATION`（取消相关错误）；`INTERNAL`（内部操作）；`UNKNOWN`（未知）；Schema 描述：错误的标准分类。 |
| `severity` | 错误或异常事件的严重程度。 | `string` | 是 | 枚举：`INFO`（信息）；`WARNING`（警告）；`ERROR`（错误）；`CRITICAL`（严重）；Schema 描述：错误或异常事件的严重程度。 |
| `retryable` | 表示该错误在技术层面是否可能通过重试缓解，不代表实际重试决策。 | `boolean` | 是 | Schema 描述：表示该错误在技术层面是否可能通过重试缓解，不代表实际重试决策。 |
| `retry_after_ms` | 建议的最短重试等待时间，单位为毫秒。 | `integer` | 否 | 最小值：`0`；Schema 描述：建议的最短重试等待时间，单位为毫秒。 |

### 3.2 `error-context.schema.json`

- **Schema 标题**：错误上下文
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/error/error-context.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：无或根类型不是对象

**用途说明：** 描述错误发生时涉及的组件、操作及关联实体。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `component` | 发生错误的组件名称。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：发生错误的组件名称。 |
| `operation` | 发生错误的操作名称。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：发生错误的操作名称。 |
| `workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `node_id` | 工作流节点的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `dispatch_id` | 一次任务派发行为的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `control_id` | 一次控制操作的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `resource_id` | 资源的稳定标识，不代表资源位置或访问权限。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.3 `error.schema.json`

- **Schema 标题**：HelpenX 错误
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/error/error.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`error_code`, `error_category`, `message`, `occurred_at`, `classification`

**用途说明：** HelpenX 跨组件统一错误契约。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `error_code` | 稳定的标准错误代码。 | `string` | 是 | 正则表达式：`^[A-Z][A-Z0-9_]{1,127}$`；Schema 描述：稳定的标准错误代码。 |
| `error_category` | 错误分类。 | `string` | 是 | 枚举：`VALIDATION`（校验错误）；`CONFIGURATION`（配置错误）；`AUTHENTICATION`（身份认证错误）；`AUTHORIZATION`（授权错误）；`RESOURCE`（资源主体）；`CAPABILITY`（能力相关错误）；`TIMEOUT`（超时错误）；`TRANSIENT`（暂时性错误）；`PERMANENT`（永久性错误）；`CANCELLATION`（取消相关错误）；`INTERNAL`（内部操作）；`UNKNOWN`（未知）；Schema 描述：错误分类。 |
| `message` | 错误的可读描述。 | `string` | 是 | 最小长度：`1`；最大长度：`4096`；Schema 描述：错误的可读描述。 |
| `occurred_at` | 错误发生时间，必须使用 UTC 时间。 | `string` | 是 | 格式：`date-time`；Schema 描述：错误发生时间，必须使用 UTC 时间。 |
| `classification` | 错误分类及处理属性的结构化信息。 | `$ref`：`error-classification.schema.json` | 是 | 引用：`error-classification.schema.json` |
| `context` | 与当前错误或操作相关的上下文信息。 | `$ref`：`error-context.schema.json` | 否 | 引用：`error-context.schema.json` |
| `details` | 与错误相关的补充信息，不得包含敏感数据。 | `object` | 否 | Schema 描述：与错误相关的补充信息，不得包含敏感数据。 |
| `cause` | 可选的底层错误信息，不得泄露内部堆栈、凭据或敏感信息。 | `object` | 否 | 不允许未声明属性；Schema 描述：可选的底层错误信息，不得泄露内部堆栈、凭据或敏感信息。 |
| `cause.error_code` | 稳定、可机器识别的错误代码。 | `string` | 否 | 正则表达式：`^[A-Z][A-Z0-9_]{1,127}$` |
| `cause.message` | 面向调用方或诊断人员的说明文本。 | `string` | 否 | 最大长度：`4096` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `error-context.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.workflow_run_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.node_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.dispatch_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.control_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.resource_id` | `../common/identifier.schema.json` |
| `error-context.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `error.schema.json` | `properties.classification` | `error-classification.schema.json` |
| `error.schema.json` | `properties.context` | `error-context.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/error/error-spec.md`](../../specs/error/error-spec.md)：错误领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
