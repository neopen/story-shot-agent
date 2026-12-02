# Schemas — 契约数据结构定义

> 所属项目：HelpenX Shared Contracts  
> 目录：`schemas/`  
> Schema 标准：JSON Schema Draft 2020-12  
> 文档编号：HEPX-SC-SCH-001  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 文档定位：Schema 目录总说明

## 1. 概述

`schemas/` 是 HelpenX Shared Contracts 的机器可验证契约定义目录。

该目录使用 JSON Schema Draft 2020-12 定义 HelpenX 各领域之间交换的数据结构和约束，包括：

- 字段名称和数据类型。
- 必填字段。
- 字段取值范围。
- 字符串格式和数值约束。
- 对象结构和数组元素约束。
- 枚举值。
- Schema 之间的引用关系。

Schema 是跨语言数据结构约束的权威定义，为 Java、Go、Python 等不同技术栈提供统一的数据结构依据。

所有参与 HelpenX 跨服务通信的系统，都必须遵循对应 Schema 的定义。

Schema 不负责定义完整的业务行为、状态转换规则、消息交互时序和传输协议。这些内容由 `specs/` 中的正式契约规范定义。

## 2. 设计原则

### 2.1 语言无关

Schema 不绑定任何具体编程语言。

不得在 Schema 中引入 Java、Go、Python 等语言专属类型、注解或实现细节。

Schema 中的数据类型必须使用 JSON Schema 标准类型表达，不得依赖某种语言的隐式类型转换。

### 2.2 技术无关

Schema 只定义数据结构和数据约束，不绑定 HTTP、gRPC、Kafka、RabbitMQ 等通信协议。

具体传输协议由对应系统和集成规范决定。

Schema 不得包含：

- HTTP 请求或响应实现细节。
- gRPC 专属类型和注解。
- 消息中间件专属元数据。
- 数据库表结构和 ORM 映射信息。
- 特定框架的序列化实现配置。

### 2.3 结构约束明确

每个 Schema 必须明确：

- 数据类型。
- 必填字段。
- 字段约束。
- 枚举范围。
- 对象扩展策略。
- 外部 Schema 引用关系。

不得依赖消费者自行猜测字段含义或结构。

### 2.4 严格定义

默认情况下，对象应使用：

`"additionalProperties": false`

只有经过明确设计、具有合理扩展需求的字段，才允许开放额外属性。

开放对象必须明确其使用范围和数据约束，不得将其作为绕过契约验证的通用入口。

对于确实需要动态键值结构的字段，应通过 `patternProperties`、`propertyNames` 或明确的值 Schema 等方式定义约束。

### 2.5 稳定性优先

Schema 是跨服务共享契约。

任何修改都必须评估：

- 生产者兼容性。
- 消费者兼容性。
- 历史消息兼容性。
- 多语言实现影响。
- 生成 SDK 和模型的影响。
- 已发布契约及其引用方的影响。

具体版本与兼容性要求遵循 `docs/governance/` 中的治理规范。

## 3. 目录结构

Schema 按照业务领域划分目录。

当前领域结构如下：

```text
schemas/
├── README.md
│
├── common/
│   ├── README.md
│   ├── identifier.schema.json
│   ├── contract-metadata.schema.json
│   ├── message-metadata.schema.json
│   ├── actor-reference.schema.json
│   └── correlation-context.schema.json
│
├── task/
├── execution/
├── workflow/
├── lifecycle/
├── capability/
├── heartbeat/
├── control/
├── event/
├── error/
├── resource/
├── observability/
├── agent/
├── assignment/
├── recovery/
├── human/
└── schedule/
```

各领域目录用于存放该领域的 Schema 文件。

每个领域必须通过自己的 `README.md` 提供字段级中文说明：

- 领域职责和 Schema 文件清单。
- 每个 Schema 的用途、根类型和正式 `$id`。
- 每个 JSON 属性的中文含义、类型或 `$ref`、必填性。
- 全部枚举值及中文解释。
- 已声明的格式、长度、数值、数组和对象约束。
- 嵌套对象及数组元素对象的递归字段说明。
- Schema 之间的实际引用关系。

领域 README 是帮助开发者理解 JSON 属性的字段级说明文档，不是独立的协议语义规范。协议行为仍以对应领域 Spec 为准。

新增领域必须经过契约设计评审，不得仅为了存放某个字段而随意创建新领域。

## 4. Schema 命名规范

### 4.1 文件命名

Schema 文件统一采用：

`<name>.schema.json`

命名要求：

- 使用小写字母。
- 多个单词使用连字符 `-` 分隔。
- 使用 `.schema.json` 作为统一后缀。
- 文件名应准确反映契约对象或用途。
- 不得使用含义模糊或与领域职责无关的名称。

示例：

```text
task.schema.json
task-dispatch.schema.json
execution-result.schema.json
worker-heartbeat.schema.json
lifecycle-transition.schema.json
```

### 4.2 Schema ID

每个 Schema 必须定义唯一的 `$id`。

统一格式：

`https://contracts.helpenx.com/schemas/<domain>/<filename>.schema.json`

例如：

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://contracts.helpenx.com/schemas/common/identifier.schema.json",
  "title": "通用标识符",
  "description": "用于跨领域引用实体的通用不透明标识符。",
  "type": "string"
}
```

约束：

1. `$id` 必须与实际领域目录和文件名一致。
2. 所有 `$id` 必须全局唯一。
3. 不得在没有正式版本治理的情况下随意改变已有 `$id`。
4. 不得使用本地文件系统路径作为正式 `$id`。
5. `$id` 是 Schema 的稳定标识，不等同于具体 Schema 版本号。
6. `$id` 的路径和命名规则必须纳入自动化验证。

### 4.3 Schema 标准

所有 Schema 必须使用 JSON Schema Draft 2020-12。

统一声明：

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema"
}
```

约束：

- 所有 Schema 必须显式声明 `$schema`。
- 不得在同一个 Schema 中混用不同 Draft 版本的语义。
- Schema 验证工具必须支持 Draft 2020-12。
- 新增关键字和约束必须符合 Draft 2020-12 标准。

## 5. 字段定义规范

### 5.1 字段命名

字段统一采用 `snake_case`。

正确示例：

```json
{
  "task_id": "task_123",
  "execution_id": "execution_123",
  "created_at": "2026-11-26T08:30:00Z"
}
```

禁止使用：

```json
{
  "taskId": "task_123",
  "executionId": "execution_123",
  "createdAt": "2026-11-26T08:30:00Z"
}
```

字段名称必须能够准确表达字段含义，避免使用无明确语义的缩写。

### 5.2 类型定义

字段必须明确声明数据类型。

常见 JSON Schema 类型：

| JSON Schema 类型 | 说明 |
|---|---|
| `string` | 字符串 |
| `integer` | 整数 |
| `number` | 数值 |
| `boolean` | 布尔值 |
| `object` | 对象 |
| `array` | 数组 |
| `null` | 空值 |

不得依赖不同语言的隐式类型转换。

需要特别注意：

- `integer` 和 `number` 不应随意混用。
- 数值精度和取值范围应根据实际语义明确约束。
- 数组应明确元素类型和必要的数量约束。
- 对象应明确属性及扩展策略。
- 允许 `null` 时必须显式声明。

### 5.3 必填字段

使用 `required` 明确声明必填字段。

示例：

```json
{
  "type": "object",
  "properties": {
    "task_id": {
      "type": "string"
    },
    "task_type": {
      "type": "string"
    }
  },
  "required": [
    "task_id",
    "task_type"
  ],
  "additionalProperties": false
}
```

注意：

- `required` 表示字段必须存在。
- `required` 不代表字段不能为 `null`。
- 字段是否允许 `null` 必须由其类型定义明确决定。
- 不得仅通过 `description` 描述必填要求而不使用 `required`。

### 5.4 描述信息

所有 Schema 的 `title`、`description` 和字段说明必须使用中文。

字段名称、枚举值、标准名称和代码标识保留原始英文形式。

描述应明确：

- 字段的实际业务含义。
- 字段的使用场景。
- 字段与其他字段之间的关系。
- 必要的取值语义和使用限制。

避免仅重复字段名称，或使用无法指导实现的模糊描述。

### 5.5 时间字段

时间字段统一采用 ISO 8601 UTC 格式，以 `Z` 表示 UTC 时区。

例如：

`2026-11-26T08:30:00Z`

时间字段应使用明确的格式约束，例如：

```json
{
  "type": "string",
  "format": "date-time",
  "description": "事件发生时间，使用 ISO 8601 UTC 格式。"
}
```

额外约束：

- 统一使用 UTC 时间。
- 必须以 `Z` 表示 UTC 时区。
- 不得使用没有时区信息的本地时间。
- 时间格式必须纳入仓库自动化验证。
- JSON Schema 的 `format` 声明不能替代实际格式校验。

对于 UTC 时区要求，应通过仓库验证机制进行补充检查。

### 5.6 标识符字段

跨领域实体标识符应使用字符串表达。

标识符作为不透明值使用，具体生成规则和业务语义由所属领域定义。

不得在公共 Schema 中绑定：

- 某种编程语言的 UUID 类型。
- 数据库自增主键。
- ORM 实体标识类型。
- 某种分布式 ID 生成器的实现类型。

标识符的格式约束应由具体领域根据实际需要定义。

## 6. Schema 引用规范

### 6.1 基本要求

不同 Schema 之间通过 `$ref` 建立引用关系。

引用应使用目标 Schema 的正式 `$id`。

示例：

```json
{
  "$ref": "https://contracts.helpenx.com/schemas/common/identifier.schema.json"
}
```

约束：

- `$ref` 必须指向已定义的 Schema 或合法的 Schema 内部位置。
- 跨文件引用优先使用目标 Schema 的完整 `$id`。
- 不得使用依赖当前工作目录或运行目录的临时路径作为正式引用。
- 引用目标必须能够被仓库验证工具解析。
- 不得通过引用引入未经过治理的外部 Schema。

仓库验证工具应通过本地 Schema Registry 加载和解析正式 `$id`，不得依赖运行时访问公网获取契约定义。

### 6.2 引用方向

Schema 依赖必须保持单向，禁止循环依赖。

基础结构可以被其他领域引用，但基础领域不得反向依赖具体业务领域。

依赖关系必须依据实际契约语义建立，不得为了复用字段而随意增加依赖。

以下仅表示基础结构被其他领域引用的概念示意：

```text
基础结构
   ↑
领域契约
   ↑
组合契约
```

该图不代表固定领域依赖顺序，也不代表所有领域必须建立上下游依赖。

实际依赖关系必须以 Schema 中的 `$ref` 为准，并遵循：

`docs/governance/schema-dependency-governance.md`

### 6.3 公共结构复用

多个领域确实共享相同语义的数据结构时，可以引用公共 Schema。

但不得为了减少几个重复字段而过度抽象。

是否放入 Common，应遵循 Common 领域规范及 Schema 依赖治理规范。

公共结构必须满足：

- 具有稳定且明确的跨领域语义。
- 不包含特定业务领域的实现细节。
- 不因单个领域的需求而频繁变化。
- 不破坏现有 Schema 依赖方向。

### 6.4 禁止循环引用

必须检查：

- 直接循环引用。
- 间接循环引用。
- 跨领域循环引用。
- 因新增 Schema 导致的依赖方向反转。
- 基础领域对上层领域的反向依赖。

Schema 依赖关系应当能够形成清晰、可维护的有向无环图（DAG）。

依赖关系检查必须纳入自动化验证流程。

## 7. Schema 与其他目录的关系

Shared Contracts 不仅包含 Schema，还包括规范文档、示例和验证测试。

各目录职责如下：

| 目录 | 定位 | 权威内容 |
|---|---|---|
| `specs/` | 正式契约规范 | 协议语义、行为、状态及交互规则 |
| `schemas/` | 机器可验证契约 | 数据结构、字段类型和结构约束 |
| `examples/` | 契约示例 | 典型合法和非法数据 |
| `tests/` | 契约验证 | Schema 验证及补充语义测试 |
| `scripts/` | 自动化工具 | Schema 检查和验证脚本 |
| `docs/governance/` | 契约治理 | 版本、兼容性、依赖和变更规则 |
| `docs/integration/` | 集成指导 | 跨服务对接和使用说明 |
| `docs/audits/` | 审计记录 | 完整性审查和整改记录 |

必须明确：

- `specs/` 解释协议为什么这样设计，以及参与方应该如何遵循协议。
- `schemas/` 定义数据必须满足什么结构和约束。
- `examples/` 提供符合或违反契约定义的数据示例。
- `tests/` 验证 Schema 和补充语义规则是否得到遵守。
- `docs/governance/` 约束契约如何设计、修改和演进。
- `docs/integration/` 指导不同系统如何正确使用和集成契约。

`schemas/<domain>/README.md` 仅作为领域 Schema 的索引和速查说明，不是独立的正式契约规范。

如果领域 README 与对应 Spec 或 Schema 不一致，应以正式 Spec 和 Schema 定义为准，并及时修正文档。

## 8. 验证要求

所有 Schema 必须纳入仓库统一验证流程。

至少需要检查：

1. JSON 文件语法正确。
2. Schema 符合 Draft 2020-12。
3. `$id` 唯一且符合目录命名规则。
4. `$ref` 均可解析。
5. Schema 不存在循环依赖。
6. 字段类型、必填项和约束合法。
7. 对象扩展策略符合规范。
8. 时间字段符合 UTC 格式要求。
9. 所有合法示例通过验证。
10. 所有非法示例被正确拒绝。
11. Schema 依赖方向符合治理规则。
12. Schema 与对应领域规范不存在明显定义冲突。

JSON Schema 无法表达的业务语义约束，应通过独立的语义测试和集成测试补充。

不得将 Schema 校验通过等同于完整的协议实现正确。

验证流程、脚本和测试用例应统一维护，避免不同领域采用不一致的验证标准。

## 9. 修改与新增流程

新增或修改 Schema 时，必须遵循以下流程：

1. 明确修改所属领域及其职责边界。
2. 检查对应 `specs/` 正式契约规范。
3. 检查相关治理规范。
4. 分析现有 Schema 依赖关系。
5. 评估生产者和消费者的兼容性。
6. 修改 Schema。
7. 同步更新领域 README。
8. 同步更新对应 Spec。
9. 更新合法和非法示例。
10. 更新自动化测试。
11. 执行完整验证。
12. 根据治理规范处理版本和变更记录。

禁止只修改 Schema 而不评估规范、示例和消费者影响。

如果修改涉及多个领域，应同时评估跨领域依赖和整体兼容性。

## 10. 版本管理原则

Schema 的 `$id` 用于标识契约，不应将其与软件发布版本混淆。

契约版本和兼容性管理遵循：

- `docs/governance/contract-governance.md`
- `docs/governance/schema-versioning-policy.md`
- `docs/governance/compatibility-policy.md`
- `docs/governance/schema-dependency-governance.md`

以下变更都必须经过兼容性评估：

- 新增字段。
- 删除字段。
- 修改字段类型。
- 调整字段必填性。
- 修改枚举值。
- 修改字段约束。
- 调整 `$ref` 引用关系。
- 修改对象扩展策略。
- 修改已有 Schema 的语义。

具体版本递增规则以正式治理规范为准。

不得仅因为 Schema 文件内容发生变化，就自行假定该变更属于兼容性变更。

## 11. 重要约束

所有 Schema 必须遵守以下约束：

- 不绑定具体编程语言。
- 不绑定具体传输协议。
- 不绑定数据库表结构和 ORM 模型。
- 不嵌入业务实现逻辑。
- 不在基础领域引入业务领域依赖。
- 不通过开放对象绕过数据约束。
- 不将 Schema 生成代码作为契约权威来源。
- 不允许不同语言自行扩展公共字段语义。
- 不允许未经过兼容性评估直接修改已发布契约。
- 不允许通过相对路径或本地文件路径绕过正式 `$id` 引用规则。
- 不允许 Schema 与对应 Spec 长期存在定义不一致的情况。

## 12. 核心原则

**Schema 定义跨服务数据结构，Spec 定义跨服务协议语义。**

Schema 必须保持语言无关、技术无关、结构明确和依赖清晰。

所有 HelpenX 服务都应以 Shared Contracts 中的正式定义作为跨服务数据交换的共同依据。
