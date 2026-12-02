# 工作流领域 Schema 字段说明

> 领域：`workflow`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`workflow-spec.md`](../../specs/workflow/workflow-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/workflow/` 存放 HelpenX Shared Contracts 的工作流领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `workflow-node-reference.schema.json` | 工作流节点引用 | 对工作流运行中某个节点的语言无关引用。 | `https://contracts.helpenx.com/schemas/workflow/workflow-node-reference.schema.json` |
| `workflow-reference.schema.json` | 工作流引用 | 对工作流定义的语言无关引用。 | `https://contracts.helpenx.com/schemas/workflow/workflow-reference.schema.json` |
| `workflow-run-reference.schema.json` | 工作流运行引用 | 对一次工作流运行实例的语言无关引用。 | `https://contracts.helpenx.com/schemas/workflow/workflow-run-reference.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `workflow-node-reference.schema.json`

- **Schema 标题**：工作流节点引用
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/workflow/workflow-node-reference.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`workflow_id`, `workflow_run_id`, `node_id`

**用途说明：** 对工作流运行中某个节点的语言无关引用。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `node_id` | 工作流节点的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `node_type` | 逻辑节点类型，不是运行时实现类。 | `string` | 否 | 最小长度：`1`；最大长度：`128`；Schema 描述：逻辑节点类型，不是运行时实现类。 |
| `node_name` | 工作流节点的可读名称。 | `string` | 否 | 最大长度：`256` |

### 3.2 `workflow-reference.schema.json`

- **Schema 标题**：工作流引用
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/workflow/workflow-reference.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`workflow_id`, `workflow_type`, `workflow_version`

**用途说明：** 对工作流定义的语言无关引用。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `workflow_id` | 工作流定义的稳定标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json`；Schema 描述：工作流定义的稳定标识。 |
| `workflow_type` | 逻辑工作流类型，与具体实现无关。 | `string` | 是 | 最小长度：`1`；最大长度：`128`；Schema 描述：逻辑工作流类型，与具体实现无关。 |
| `workflow_version` | 工作流定义版本。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；Schema 描述：工作流定义版本。 |
| `display_name` | 用于界面或报告展示的可读名称。 | `string` | 否 | 最大长度：`256` |

### 3.3 `workflow-run-reference.schema.json`

- **Schema 标题**：工作流运行引用
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/workflow/workflow-run-reference.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`workflow_id`, `workflow_run_id`

**用途说明：** 对一次工作流运行实例的语言无关引用。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `workflow_type` | 工作流的逻辑类型标识。 | `string` | 否 | 最小长度：`1`；最大长度：`128` |
| `workflow_version` | 工作流定义版本，不等同于软件或 Agent 版本。 | `string` | 否 | 最小长度：`1`；最大长度：`64` |
| `created_at` | 对象或记录创建时间。 | `string` | 否 | 格式：`date-time` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `workflow-node-reference.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `workflow-node-reference.schema.json` | `properties.workflow_run_id` | `../common/identifier.schema.json` |
| `workflow-node-reference.schema.json` | `properties.node_id` | `../common/identifier.schema.json` |
| `workflow-reference.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `workflow-run-reference.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `workflow-run-reference.schema.json` | `properties.workflow_run_id` | `../common/identifier.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/workflow/workflow-spec.md`](../../specs/workflow/workflow-spec.md)：工作流领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
