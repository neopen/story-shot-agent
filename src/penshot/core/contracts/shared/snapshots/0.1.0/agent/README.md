# 智能体领域 Schema 字段说明

> 领域：`agent`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`agent-spec.md`](../../specs/agent/agent-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/agent/` 存放 HelpenX Shared Contracts 的智能体领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `agent-definition.schema.json` | 智能体定义 | 描述智能体的身份、版本、领域分类和对外任务接口信息。 | `https://contracts.helpenx.com/schemas/agent/agent-definition.schema.json` |
| `agent-reference.schema.json` | 智能体引用 | 用于跨组件引用一个确定版本的智能体。 | `https://contracts.helpenx.com/schemas/agent/agent-reference.schema.json` |
| `agent-result.schema.json` | 智能体领域结果 | 描述智能体成功产生的领域结果及其关联资源。 | `https://contracts.helpenx.com/schemas/agent/agent-result.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `agent-definition.schema.json`

- **Schema 标题**：智能体定义
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/agent/agent-definition.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`agent_id`, `agent_version`, `display_name`, `agent_type`, `supported_task_types`

**用途说明：** 描述智能体的身份、版本、领域分类和对外任务接口信息。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `agent_id` | 智能体稳定标识。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：智能体稳定标识。 |
| `agent_version` | 智能体版本，使用语义化版本格式。 | `string` | 是 | 最小长度：`1`；最大长度：`128`；正则表达式：`^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$`；Schema 描述：智能体版本，使用语义化版本格式。 |
| `edition` | 可选产品版本标签，如 `community`、`professional`。 | `string` | 否 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[a-z][a-z0-9-]*$`。仅用于产品、授权和统计，不作为调度依据。 |
| `display_name` | 智能体展示名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：智能体展示名称。 |
| `description` | 智能体功能和职责说明。 | `string` | 否 | 最大长度：`4096`；Schema 描述：智能体功能和职责说明。 |
| `agent_type` | 智能体领域分类。 | `string` | 是 | 枚举：`CREATIVE`（含义以领域规范为准）；`ANALYSIS`（含义以领域规范为准）；`TRANSFORMATION`（含义以领域规范为准）；`QUALITY`（含义以领域规范为准）；`GENERAL`（含义以领域规范为准）；Schema 描述：智能体领域分类。 |
| `supported_task_types` | 智能体能够处理的任务类型标识。 | 数组，元素类型 `string` | 是 | 最少元素数：`1`；元素唯一：`True`；Schema 描述：智能体能够处理的任务类型标识。 |
| `input_contract_id` | 智能体输入数据契约的标识或 URI。 | `string` | 否 | 最小长度：`1`；最大长度：`512`；Schema 描述：智能体输入数据契约的标识或 URI。 |
| `output_contract_id` | 智能体输出数据契约的标识或 URI。 | `string` | 否 | 最小长度：`1`；最大长度：`512`；Schema 描述：智能体输出数据契约的标识或 URI。 |
| `supports_streaming` | 是否支持流式输出。 | `boolean` | 否 | Schema 描述：是否支持流式输出。 |
| `provider` | 智能体提供方或维护方。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：智能体提供方或维护方。 |
| `metadata` | 智能体扩展元数据，不用于存储执行状态或敏感凭据。 | `object` | 否 | Schema 描述：智能体扩展元数据，不用于存储执行状态或敏感凭据。 |

### 3.2 `agent-reference.schema.json`

- **Schema 标题**：智能体引用
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/agent/agent-reference.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`agent_id`, `agent_version`

**用途说明：** 用于跨组件引用一个确定版本的智能体。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `agent_id` | 智能体稳定标识，不应因版本升级而改变。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：智能体稳定标识，不应因版本升级而改变。 |
| `agent_version` | 智能体版本，使用语义化版本格式。 | `string` | 是 | 最小长度：`1`；最大长度：`128`；正则表达式：`^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$`；Schema 描述：智能体版本，使用语义化版本格式。 |
| `edition` | 可选产品版本标签，如 `community`、`professional`。 | `string` | 否 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[a-z][a-z0-9-]*$`。仅用于产品、授权和统计，不作为调度依据。 |
| `display_name` | 智能体展示名称。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：智能体展示名称。 |

### 3.3 `agent-result.schema.json`

- **Schema 标题**：智能体领域结果
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/agent/agent-result.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`agent`, `result_type`, `result_data`, `produced_at`

**用途说明：** 描述智能体成功产生的领域结果及其关联资源。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `agent` | 用于表达 agent 的信息。 | `$ref`：`https://contracts.helpenx.com/schemas/agent/agent-reference.schema.json` | 是 | 引用：`https://contracts.helpenx.com/schemas/agent/agent-reference.schema.json` |
| `result_type` | 领域结果类型。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：领域结果类型。 |
| `result_data` | 智能体产生的领域结果数据。 | `object` | 是 | Schema 描述：智能体产生的领域结果数据。 |
| `artifacts` | 智能体产生或关联的资源产物。 | 数组，元素引用 `https://contracts.helpenx.com/schemas/resource/resource-artifact.schema.json` | 否 | Schema 描述：智能体产生或关联的资源产物。 |
| `artifacts[]` | 数组中每个元素均遵循引用 Schema 的定义。 | `$ref`：`https://contracts.helpenx.com/schemas/resource/resource-artifact.schema.json` | 数组元素 |  |
| `produced_at` | 领域结果产生时间，必须使用 UTC。 | `string` | 是 | 格式：`date-time`；Schema 描述：领域结果产生时间，必须使用 UTC。 |
| `metadata` | 领域结果扩展信息。 | `object` | 否 | Schema 描述：领域结果扩展信息。 |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `agent-result.schema.json` | `properties.agent` | `https://contracts.helpenx.com/schemas/agent/agent-reference.schema.json` |
| `agent-result.schema.json` | `properties.artifacts.items` | `https://contracts.helpenx.com/schemas/resource/resource-artifact.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 子目录与 Agent 专属契约

`schemas/agent/<agent>/` 用于保留各专业 Agent 的公开专属契约。当前预留：`penshot/`、`pengen/`、`penclip/`、`penplot/`。

约定：

1. **只放 Agent 专属契约**：仅该 Agent 使用、且需要跨进程/跨语言/跨版本发布的请求、响应或领域结果。
2. **跨 Agent 共享的产物必须放在中立产物域**（如 `schemas/production/`），不得放进某个 Agent 的命名空间，避免下游反向依赖实现方。
3. `internal/` 子目录只允许本 Agent 引用；对外暴露时必须提升为正式契约。
4. Agent 命名空间可以 `$ref` 中立域；**中立域不得 `$ref` 任何 `agent/<agent>/`**。
5. 新增文件需同步该子目录 README、`schemas/index.json`、`specs/contract-registry.md`、示例与非法 Fixture 映射。

详见 [`penshot/README.md`](penshot/README.md)。

## 7. 相关规范

- [`specs/agent/agent-spec.md`](../../specs/agent/agent-spec.md)：智能体领域协议语义规范。
- [`penshot/README.md`](penshot/README.md)：PenShot 专属契约命名空间约定。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
