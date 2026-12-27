# PenShot 结构化 Finding 驱动的 LLM 修复链路设计

> 文档编号：PENSHOT-LLM-REPAIR-001  
> 文档版本：0.2.0  
> 文档状态：Proposed（待评审，未批准）  
> 适用仓库：`story-shot-agent`（Community）  
> 适用包名：`penshot`  
> 最后更新：2026-12-27

---

## 0. 评审已定决策

v0.2.0 固化了以下评审结论，正文按此展开：

- **D1 路由词表**：新建 `FindingCodeSpec` 码表模块作为唯一路由词表；canonical 码统一为 `UPPER_SNAKE`，一码一概念；码决定目标阶段、维度、默认严重度与修复类型，目标对象只放在 `target_refs`。现有 `RuleType` 小写码与忠实度大写码在阶段 1 一次性并入/迁移，不保留长期别名层。
- **D2 LLM 可输出规则码**：LLM 审查允许输出规则码并复用既有码定义；命中已注册规则执行器的码优先走规则修复（“先规则后模型”）。阶段 1–4 中尚无注册执行器的规则码回退到既有 `repair_params` 阶段修复分支，阶段 5 迁入统一注册表。
- **D3 废弃 LLM 合成码**：`llm_<type>_<fragment_id>` 在代码中无执行器或修复分支消费，且把目标对象嵌入码中，破坏稳定性与可路由性，直接删除；未命中码表的 LLM 输出统一归入 `UNCLASSIFIED` 人工项，不再合成新码。
- **D4 控制流方案 A**：采用图内状态机。新增持久化 `RepairState`（挂 `DomainState`，随检查点保存）与 `REPAIR_EXECUTE` 节点；审计节点只负责审查、归一化、规划与复审裁决；`convert_prompt` patch 走 `AUDIT_QUALITY → REPAIR_EXECUTE → AUDIT_QUALITY` 自环，其余阶段经 `rebuild_from` 复用既有阶段节点重建。
- **D5 不考虑兼容**：项目尚未定版，不设计旧码别名、旧检查点迁移或旧字段兼容；模型、调用点与测试在对应阶段一次性更新。
- **D6 忠实度确定性 loop**：现有节点内同步 `run_repair_loop` 作为确定性快路径保留到阶段 3，阶段 4 并入 `RepairState` 账本并移除节点内专用循环。

---

## 1. 背景

当前质量闭环由三部分组成：

- 规则修复器：处理确定性、可枚举的领域问题；
- 阶段修复：由 `parse_script`、`segment_shot`、`split_video`、`convert_prompt` 等阶段各自通过 `repair_params` 执行修复；
- LLM 审查：输出自然语言问题描述与修复建议。

实际运行中暴露出以下问题：

1. LLM 审查结果缺少稳定的码、目标引用和验收标准：现有 `llm_<type>_<fragment_id>` 兜底码把目标嵌进码里，既无法被执行器预注册，也无法跨轮比较；归一化后仍会出现 `issue_codes=[]`。
2. 修复建议是自由文本，下游拿不到可精确执行的目标，只能整段重生成镜头或提示词。
3. 全量重生成会引入新的不确定变化，复审时出现分数抖动、问题转移或严重级别升高。
4. 修复没有产物快照和回滚机制，越修越差时无法恢复。
5. 主质量（`quality_repair_fingerprint`）与忠实度（`reflection_history`）各自维护账本，收敛判断、人工介入与下游重建口径不统一；忠实度还依赖 `SCRIPT_SCENE_NOT_COVERED` 的代码特判。
6. 修复参数无效时仍会返回 `NEEDS_REPAIR`，导致重复调用 LLM 转换与 LLM 审查；现有 `_check_quality_repair_convergence` 只覆盖主质量重复指纹，不覆盖空 `issue_codes` 或 patch 无效的场景。

---

## 2. 目标与非目标

### 2.1 目标

- 所有自动修复输入统一为**结构化 Finding**：包含稳定码、目标引用、证据、期望结果与验收语义。
- 路由词表闭环：Finding 的码来自单一码表，码决定阶段与修复类型，目标只由 `target_refs` 表达。
- LLM 修复以**受约束 patch** 交付，不直接重写完整产物；patch 语法按阶段强类型校验。
- 修复后必须经过独立复审（确定性检查 + LLM 复核），复审按指纹与修复前基线比较，支持**快照、差异检查与失败回滚**。
- 自动修复有明确的预算、尝试次数与收敛守卫，无法取得进展时停止并转人工。
- 控制流以持久化状态机（方案 A）驱动，跨图节点可断点恢复；不再维护第二套修复账本。

### 2.2 非目标

- 不把 LLM 输出作为最终质量结论；LLM 复核不能替代确定性契约校验与码级确定性检查。
- 不改变 `FilmPlan` 公开契约、REST/MCP 接口语义或阶段边界。
- 不在社区版引入新的执行型外部依赖；LLM 能力通过现有 Provider 抽象接入。
- 不让 LLM 修复器修改源剧本结构、角色锚点或片段结构约束（除非码表与阶段白名单显式允许）。
- v0.2 的 patch 只支持字段替换，不支持增删对象（新增镜头/片段/元素等结构操作留待后续版本单独设计 patch 语法）。
- 不保证与 v0.1.0 草案的模型字段兼容；未定版，直接一次性迁移。

---

## 3. 核心原则

1. **先规则后模型**：命中已注册规则执行器的码优先规则修复，LLM 只处理规则无法覆盖的语义/表达类问题。
2. **一码一概念，检测通道与执行通道正交**：同一问题只允许一个 canonical 码；码由规则或 LLM 检出，由 rule / semantic / rebuild / manual 四类通道之一执行。
3. **码定阶段，target 定对象**：问题码决定目标产物所属阶段与修复类型；目标对象只由 `target_refs` 表达，禁止把目标 ID 编进码。
4. **最小改动**：patch 只允许修改码所在阶段的字段白名单及其声明闭包，其他对象不得被重写。
5. **结构化验收**：修复是否成功由码级确定性检查 + 独立复审共同判定，不采信模型自述。
6. **可回滚**：每轮修复基于基线快照执行，复审变差或越界新增阻断时回滚。
7. **有界执行**：单 Finding 尝试次数、轮次、动作数、耗时与 token 均有上限；同一指纹连续无进展即停止。
8. **人工可接管**：预算耗尽或连续失败时，人工上下文必须包含 Finding 清单、已尝试 patch 摘要与失败原因。

---

## 4. 路由词表与 Finding 归一化

### 4.1 现状问题

当前四套命名空间并存：`RuleType` 小写码（如 `prompt_empty`）、忠实度大写码（如 `SCRIPT_EVENT_NOT_COVERED`）、LLM 兜底合成码（`llm_<type>_<fragment_id>`）、`repair_params.issue_types` 的 `IssueType` 分类。码同时承担“问题类型、目标定位、执行器路由”三种职责，导致 LLM 产出的码不可路由、不可比较。

### 4.2 `FindingCodeSpec`

新建纯数据模块 `core/domain/quality_loop/finding_codes.py`（不依赖 LLM、不依赖 Provider）：

```python
@dataclass(frozen=True)
class FindingCodeSpec:
    code: str                                       # canonical，UPPER_SNAKE
    stage: str | None                               # 目标产物所属阶段；UNCLASSIFIED 为 None
    dimension: ReviewDimension
    severity: ReviewSeverity                        # 默认严重度
    root_cause: str
    repair_kind: str                                # "rule" | "semantic" | "rebuild" | "manual"
    description: str                                # 写入审计 prompt 的一句话定义
    deterministic_checks: tuple[str, ...] = ()      # 该码可确定性验证的约束 ID
    depends_on_codes: tuple[str, ...] = ()          # 同阶段内的顺序依赖
    report_issue_type: IssueType = IssueType.OTHER  # 投影到 BasicViolation 用
```

| 字段 | 说明 |
|---|---|
| `code` | 唯一路由键，`UPPER_SNAKE`；对外输入只做 `strip().upper()` 后查表 |
| `stage` | 目标产物所属阶段：`parse_script` / `segment_shot` / `split_video` / `convert_prompt` / `route_model`（`route_model` 当前无码，保留扩展）；由码决定，不由 LLM 决定 |
| `dimension` / `severity` | 归一化时由 spec 派生；审计给的原始值只用于上调到阻断级 |
| `root_cause` | 替代 `ROOT_CAUSE_BY_ISSUE` 硬编码字典 |
| `repair_kind` | 执行通道：`rule`（注册表规则执行器）、`semantic`（LLM patch 执行器）、`rebuild`（触发阶段重建）、`manual`（只入人工项） |
| `deterministic_checks` | 该码可确定性验证的约束列表；复审时先于 LLM 复核执行 |
| `depends_on_codes` | 同阶段内的顺序依赖，替代 `reflection.py` 的 `dependency_codes` |
| `report_issue_type` | 投影到 `BasicViolation.issue_type` 时使用的类别 |

### 4.3 码表规则与初始码集

- **canonical 统一 `UPPER_SNAKE`**：阶段 1 将 `RuleType` 成员值一次性改为 canonical 大写形式（如 `prompt_empty` → `PROMPT_EMPTY`），同步更新审计 prompt 码表、各阶段 `_apply_repair_params` 判定分支、测试与示例；不保留小写别名层。
- **忠实度码直接并入**：现有大写码（`SCRIPT_EVENT_NOT_COVERED` 等）原样登记进码表并补齐 `stage` / `repair_kind`。
- **一概念一码**：规则可检出的问题不再另设语义码；新 semantic 码只在规则完全无法区分该问题时新增。近义词必须合并或由 spec 的 `description` 划清边界。
- **LLM 可输出规则码**：审计 prompt 按阶段同时给出该阶段的 `semantic` 码与 `rule` 码；LLM 输出 `rule` 码且执行器已注册时走规则修复，执行器校验 Finding 证据与目标，不匹配时返回 `NO_CHANGE` / `MANUAL`，不接受模型自述成功。
- **未知码不合成**：任何不在码表中的输出归入 `UNCLASSIFIED`（`repair_kind="manual"`），只进入人工清单与观测统计。

`repair_kind="semantic"` 的初始码集只设 `convert_prompt` 阶段 3 个，每个码声明可确定性验证的部分：

| code | stage | dimension | deterministic_checks | 说明 |
|---|---|---|---|---|
| `PROMPT_SOURCE_ACTION_LOST` | convert_prompt | prompt_alignment | `source_action_anchor_present` | 提示词有泛化动作描述，但源元素中的具体动作锚点在提示词中缺失 |
| `PROMPT_VISUAL_DETAIL_LOST` | convert_prompt | completeness | `named_entities_present` | 源场景/道具/角色关键视觉细节（名称集合）在提示词中缺失 |
| `PROMPT_DIALOGUE_CUE_MISMATCH` | convert_prompt | fidelity | `dialogue_speaker_set_preserved` | 对白 cue 的说话人、数量或语义与源对白不一致 |

阶段 3 为 `split_video` 增加语义码 `FRAGMENT_BOUNDARY_MISALIGNED`，其 patch 仅允许目标片段 `duration` 与相邻片段 `adjacent[].{fragment_id,duration,start_time}`（`neighbors` / `adjacent_fragments` 为兼容输入别名），并校验时长范围、时间线连续与元素覆盖不变。

阶段 4 为 `segment_shot` 增加语义码 `SHOT_DESCRIPTION_SOURCE_DRIFT`（只允许替换 `description` 或追加 `element_ids`，校验镜头数量、原元素子集与新增元素来源合法），为 `parse_script` 增加语义码 `SCRIPT_ELEMENT_TEXT_DRIFT`（只允许替换已有元素的 `content` / `description`，校验新文本为原剧本归一化子串且场景/元素/角色结构不变）。`parse_script` 的 replace-only patch 不改场景、角色与全局元数据，因此不需要触发 `GENERATE_ASSETS` 刷新资产锚点，`rebuild_from = segment_shot`。

其他 `repair_kind` 的初始归属：

- `rule`：已有确定性规则分支的问题码；阶段 1–4 未注册执行器的码由既有 `repair_params` 阶段修复分支消化（迁移期映射表，阶段 5 删除）。
- `rebuild`：`SCRIPT_SCENE_NOT_COVERED`（`stage=segment_shot`，`rebuild_from=segment_shot`），替代审计节点中的代码特判。
- `manual`：`UNKNOWN_SOURCE_ELEMENT_REFERENCE`、`SOURCE_EVENT_ORDER_INVERSION`、`SCRIPT_PARSE_COVERAGE_LOW`、`SCRIPT_SCENE_HEADER_LOSS`、`SCRIPT_DIALOGUE_LOSS`、`UNCLASSIFIED` 等当前无自动修复能力的码。

### 4.4 归一化规则

```text
输入 Finding（rule 审查器 / LLM 审查 / 人工）
  → 码归一化：strip().upper() 后查 FindingCodeSpec；未命中 → UNCLASSIFIED
  → 码决定 stage / dimension；审计给出的 stage/dimension 仅做一致性记录
  → 严重度归一化：仅允许上调（warning → blocking），不允许下调到 spec 默认以下
  → target_refs 解析：必须至少解析到一个当前产物对象，否则归入人工项
  → source_refs 校验：LLM 给出的 source_refs 必须存在于 script_intent 元素/场景集合
  → 指纹派生：fingerprint = sha256(code | sorted(target_refs))
```

- **禁止空码**：归一化后每个 Finding 必有已查表的 spec；`UNCLASSIFIED` 是合法的“无自动修复”结果，但不得进入任何执行器。
- **规则审查器产出的适配**：把 `BasicViolation` 归一化为 Finding 时，`code` 取 canonical 码，`target_refs` 取 `fragment_id` / 目标对象 ID，`source_refs` 从该片段 `element_ids` 回填，`evidence` 取 `issue_desc` / `issue_value`，`expected` 取 spec `description`。
- **严重度映射**：canonical 用 `ReviewSeverity`（`blocking` / `warning` / `info`）。输入归一化：`critical` / `error` / `major` → `blocking`，`moderate` / `warning` → `warning`，`info` → `info`；投影到报告时：`blocking` → `critical`，`warning` → `warning`，`info` → `info`。
- **指纹**：`sha256(f"{code}|{','.join(sorted(target_refs))}")`，仅由系统派生，不含 `message`、`evidence` 等自由文本，不由 LLM 提供。同一问题在复审中被改写措辞、降级时指纹不变。

### 4.5 路由解析

```text
resolve_route(finding):
  spec = FINDING_CODES[finding.code]          # 归一化已保证存在
  1. spec.repair_kind == "manual"             → 人工项
  2. spec.repair_kind == "rebuild"            → rebuild：rebuild_from = spec.stage
  3. spec.repair_kind == "rule"
       registry.has_executor(spec.code)       → rule：executor_ref = spec.code
       否则且迁移期该码有阶段修复分支         → legacy_rule：executor_ref = f"stage_repair:{spec.stage}"
       否则                                   → 人工项
  4. spec.repair_kind == "semantic"
       finding.source == "llm_audit"
       且 LLM 修复已启用                       → llm：executor_ref = f"llm:{spec.stage}"
       否则                                   → 人工项
```

- `RepairExecutorRegistry` 的查找键从 `action.issue_code` 改为 `action.executor_ref or action.issue_code`。
- LLM 执行器按阶段注册一次（`registry.register("llm:convert_prompt", ...)`），不按每个码注册。
- `plan_reflection` 的 `DEFAULT_HINTS` 白名单替换为 `resolve_route`；`root_cause` 与 `depends_on_codes` 均来自 spec。

---

## 5. Finding 契约

`SemanticFinding` 直接重定义为结构化 Finding（未定版，不做字段兼容）：

```json
{
  "finding_id": "audit_7f3a:001",
  "code": "PROMPT_SOURCE_ACTION_LOST",
  "dimension": "prompt_alignment",
  "severity": "blocking",
  "stage": "convert_prompt",
  "target_refs": ["frag_001"],
  "source_refs": ["elem_003", "elem_004"],
  "evidence": {
    "target_excerpt": "手指悬停，气氛紧张",
    "source_excerpt": "周宁的手指悬在门铃上，迟迟没有按下",
    "rule": "prompt must preserve concrete source action"
  },
  "expected": "明确写出“手指悬在门铃上未按下”的动作及主体",
  "message": "提示词未体现源剧本中的具体动作",
  "fingerprint": "sha256:0c1f…",
  "source": "llm_audit"
}
```

| 字段 | 产出方 | 说明 |
|---|---|---|
| `finding_id` | 系统 | 单次审计内唯一（`audit_run_id:序号`）；仅用于本轮 action↔finding 关联，不跨轮 |
| `code` | 审计（规则 / LLM） | 必须命中码表 canonical 码；决定 `stage` / `dimension` / 修复类型 |
| `dimension` | spec 派生 | 以 spec 为准 |
| `severity` | 审计原始值 + 归一化 | `blocking` / `warning` / `info`；只允许相对 spec 默认值上调 |
| `stage` | spec 派生 | 目标产物所属阶段 |
| `target_refs` | 审计 | 被修复对象 ID（片段、镜头、场景、元素等） |
| `source_refs` | 审计 | 事实依据引用；必须存在于源剧本结构化集合 |
| `evidence` | 审计 | `target_excerpt` / `source_excerpt` / `rule`；LLM 给出的摘录必须逐字来自输入 |
| `expected` | 审计 | 可验证的期望结果；`semantic` 码必填 |
| `message` | 审计 | 人类可读描述；不参与指纹与匹配 |
| `fingerprint` | 系统派生 | `sha256(code \| sorted(target_refs))`；跨轮收敛与尝试次数记账键 |
| `source` | 系统 | `rule` / `llm_audit` / `human` |
| `confidence` | 审计（可选） | 仅用于排序，不参与路由 |

模型变更（阶段 1 同步更新调用点）：

- `output_refs` 重命名为 `target_refs`，涉及 `compare_findings`、`_resolve_action_finding`、`plan_reflection` 及投影函数；
- 新增 `finding_id`、`expected`、`source`；`repair_hint` 移除（由 `expected` 与修复历史承接）；
- 模型不再接受未归一化码进入修复链路；`finding_id` 与 `fingerprint` 由归一化阶段写入。

---

## 6. 审计侧契约

### 6.1 输入上下文

LLM 审查器除现有片段信息外，必须携带结构化依据，才能填出 `source_refs` 与 `evidence.source_excerpt`：

- 目标产物片段：`fragment_id`、`duration`、`prompt`、模型、`audio.dialogue_cues`（按 token 预算截断并保留首尾，截断需在输出中标注）；
- 每个片段经 `element_ids`（片段及所属镜头）关联的源元素：元素 ID、类型、说话人、内容摘录；场景摘要、角色外观锚点、全局风格约束；
- 本阶段可报码表：`semantic` 码 + `rule` 码及各自 `description`；
- 复审场景下的上一轮失败历史摘要（见 §9）。

### 6.2 输出 Schema

```json
{
  "status": "NEEDS_REVIEW",
  "quality_score": 72,
  "issues": [
    {
      "code": "PROMPT_SOURCE_ACTION_LOST",
      "target_refs": ["frag_001"],
      "source_refs": ["elem_003"],
      "evidence": {
        "target_excerpt": "手指悬停，气氛紧张",
        "source_excerpt": "周宁的手指悬在门铃上，迟迟没有按下"
      },
      "expected": "写出“手指悬在门铃上未按下”的动作及主体",
      "message": "提示词未体现源剧本中的具体动作",
      "severity": "blocking"
    }
  ]
}
```

校验流程：

1. 严格 JSON 解析，失败最多重试一次；
2. 字段白名单校验：不接受 `finding_id` / `fingerprint` / `stage` / `dimension`，出现则忽略；
3. 码归一化查表，未命中 → `UNCLASSIFIED`；
4. `evidence` 摘录逐字子串校验（针对传入的对应片段/源元素文本），失败项丢弃并记录到审计元数据；
5. `target_refs` 必须解析到当前产物对象；`expected` 对 `semantic` 码必填；
6. 丢弃与归一化统计写入 `audit_report.metadata["finding_normalization"]`，不得静默吞掉。

### 6.3 校验与投影

- **Finding 是内部修复契约**；`BasicViolation` / `audit_report` 是面向 REST/产物的投影，二者由 `project_finding_to_violation(finding)` 单向映射：`issue_code` = canonical 码、`issue_type` = `spec.report_issue_type`、`source_node` = `stage` 对应节点、`fragment_id` = 首个片段类 `target_refs`、`severity` 按 §4.4 映射。
- 结构化修复路由与收敛判断只读取 Finding 与 `RepairState`，不再依赖 `audit_report.status` 的旧阈值分支；报告状态仅用于外部展示与兼容字段。

---

## 7. 修复规划与执行

### 7.1 Repair Planner

1. 读取归一化后的 Finding 列表，按 `fingerprint` 去重；同一问题只生成一个修复动作。
2. 剔除 `manual` 项；查询 `RepairState.ledger`，同一指纹尝试次数达到上限直接转人工。
3. 按 `spec.stage` 分组，选取**最上游的可行动阶段**作为本轮目标阶段（`parse_script` < `segment_shot` < `split_video` < `convert_prompt`）；每轮只处理一个阶段，避免同轮跨阶段级联失效。
4. 为该阶段每个指纹生成至多一个 `RepairAction`：

   | 字段 | 说明 |
   |---|---|
   | `action_id` | `repair:{cycle_id}:{round}:{index}` |
   | `issue_code` | canonical 码 |
   | `executor_kind` | `rule` / `legacy_rule` / `llm` / `rebuild` |
   | `executor_ref` | registry 查找键：`code` 或 `llm:<stage>` 或 `stage_repair:<stage>` |
   | `target_stage` / `target_refs` | 目标阶段与对象 |
   | `finding_ids` | 关联本轮 Finding（审计内 ID） |
   | `expected_revision` | 规划时的 `FilmPlan.revision`（同轮所有动作一致） |

5. 依赖与顺序：`spec.depends_on_codes` 生成 `depends_on`；同阶段内 `rule` / `legacy_rule` 先于 `llm`。
6. 预算裁剪：超出单 Finding 尝试上限、轮次或动作预算的 Finding 直接登记人工项，不得用空动作占位。
7. 阶段内动作按冲突批次计算授权闭包（见 §7.3）；`rebuild` 动作不生成 patch，只写 `rebuild_from`。

### 7.2 LLM Repair Executor

LLM 修复器按阶段注册为 `llm:<stage>`，在 `REPAIR_EXECUTE` 节点内调用，输出受约束补丁而非完整产物：

```json
{
  "finding_id": "audit_7f3a:001",
  "target_id": "frag_001",
  "expected_revision": 7,
  "patch": {
    "prompt": "中景，周宁站在门前，手指悬在门铃上迟迟没有按下，雨夜冷光，低饱和"
  },
  "reason": "补充源剧本中的具体动作，不改变角色、场景、景别和时长"
}
```

- **输入上下文**：目标对象及其关联上下文、`source_refs` 对应源元素与场景摘要、角色外观锚点、全局风格约束、Finding 结构字段、码 spec 与允许 patch schema、该指纹的精简失败历史。
- **硬约束**：严格 JSON + 阶段 Pydantic patch schema 校验，解析失败最多重试一次；`finding_id` 与 `target_id` 必须匹配本轮 action；`expected_revision` 必须与当前一致；字段不在白名单即拒绝。
- **独立算子**：审计与修复使用独立 prompt、独立配置；两者的模型与 prompt 版本记入审计元数据。
- **失败处理**：重试后仍不合法或校验失败记为 `FAILED`，计入该指纹尝试次数，不产生部分修改。

### 7.3 Patch 协议与阶段白名单

语义约定：

- `patch` 内**缺省字段 = 不修改，出现字段 = 整值替换**；不接受 JSON Patch 的 `add` / `remove` / `move` 等结构操作。
- v0.2 只支持替换，不允许新增或删除镜头、片段、元素对象；需要结构操作时另行扩展 patch schema。
- 列表字段（如 `dialogue_cues`）出现时视为整表替换，必须给出完整列表；不允许用空列表清空已有内容。

| 阶段 | 允许修改 | 不可修改 | 连带闭包（允许派生重算） | 确定性检查 |
|---|---|---|---|---|
| `convert_prompt` | `prompt`、`negative_prompt`、`audio.dialogue_cues[].text/delivery` | `fragment_id`、`duration`、`model`、`seed`、`style`、`main_character`、`camera`、`requires_special_attention`、音频其余字段 | 无（仅目标片段） | 说话人集合不增不减；角色名/外观锚点在 prompt 中保留；prompt 非空且在长度上下限内；契约校验通过 |
| `split_video` | 目标片段 `duration`、相邻片段边界（`duration`、`start_time`） | `id`、`shot_id`、`scene_id`、`element_ids`、对白归属、片段顺序 | 相邻片段 `start_time/duration`、`FragmentSequence.stats` | 每个片段满足契约时长范围（上限 5 秒、满足模型下界）；时间线连续无 gap/overlap；元素覆盖不减少；对白归属不变 |
| `segment_shot` | 镜头 `description`、`element_ids`（仅可追加源元素） | `id`、`scene_id`、`duration`、`shot_type`、`start_time`、`is_transition` | `ShotSequence.stats`、下游重建 | 原 `element_ids` 必须是新集合子集；新增 ID 必须存在于源元素；不新增镜头对象 |
| `parse_script` | 已有元素的描述文本 | 元素 ID、类型、顺序、说话人、场景结构、角色设定 | 下游重建 | 新文本必须是原文可查（归一化子串匹配）；不得删除元素/角色/场景；不新增元素对象 |

- **授权闭包**：`authorized_refs = target_refs ∪ closure(stage, target_refs)`；执行器报告的 `modified_refs` 必须为其子集（沿用 `RepairExecutorRegistry` 越权拒绝机制，闭包由阶段 patch 规格计算）。
- **diff 范围检查**：比较对象只含语义字段；闭包内派生字段（时间戳、序号、`stats`）按不变式校验而不参与“越界修改”判定。
- **示例**（`convert_prompt`，`dialogue_cues` 整表替换且须保留原 `speaker_id` 集合）：

```json
{
  "finding_id": "audit_7f3a:001",
  "target_id": "frag_001",
  "expected_revision": 7,
  "patch": {
    "prompt": "中景，周宁站在门前，手指悬在门铃上迟迟没有按下，雨夜冷光，低饱和",
    "dialogue_cues": [
      {"speaker_id": "char_001", "text": "你还没睡？", "delivery": "压低声音"}
    ]
  },
  "reason": "补充源剧本中的具体动作，不改变角色、场景、景别和时长"
}
```

### 7.4 事务应用与 `expected_revision`

- 一轮的所有动作在目标产物深拷贝上依次应用，整轮一个事务：任一动作失败或校验失败则整轮不提交；成功后将目标产物经 `DomainState` 视图 setter 写回，使 `FilmPlan` 与缓存视图同步。
- 提交通道覆盖五类产物：`parsed_script`、`shot_sequence`、`fragment_sequence`、`instructions`、`route_plan`（现有 registry 只写回 `shot_sequence`）。
- `expected_revision` 统一取 `FilmPlan.revision`：规划时写入、`REPAIR_EXECUTE` 提交前校验、提交成功后自增一次（同轮批量动作共用一个 revision，不存在批内陈旧）。
- **幂等**：`pending_round` 记录 `round_id`、规划时的 revision 与 patch 摘要；检查点恢复后若本轮已提交（revision 已自增且 ledger 有 applied 记录）则跳过应用只补路由；revision 与预期不一致且不是本轮回放时拒绝执行并转人工。

---

## 8. 控制流、快照与复审

### 8.1 现状与目标

现状存在三条互不相通的回路：忠实度节点内同步 loop（仅 `shot_sequence`、确定性复审）、忠实度 `fidelity_rebuild_pending` 图回路（整段重建）、主质量 `repair_params` 图回路（整段重生成 + 独立指纹守门）。目标结构将这三种修复统一为**图内状态机**：一轮修复 = 一次 `REPAIR_EXECUTE` + 可选的阶段重建 + 一次审计节点复审。

### 8.2 `RepairState`

挂在 `DomainState` 上并随检查点保存（替代 `reflection_history`、`reflection_plan`、`reflection_round`、`reflection_execution_results`、`reflection_loop_report`、`quality_repair_fingerprint`、`quality_repair_stagnant_rounds`、`fidelity_*` 等旧字段）：

```python
class RepairState(BaseModel):
    cycle_id: str
    phase: Literal["idle", "planned", "applied", "rebuilding", "reauditing", "done"]
    round_index: int = 0
    budget: RepairBudgetState        # 上限 + 已用（rounds/actions/seconds/tokens）
    started_at: float                # wall clock，跨检查点累计耗时
    open_findings: list[dict] = []   # 当前基线的未解决 Finding
    ledger: dict[str, dict] = {}     # key = fingerprint，见 §9
    history: list[dict] = []         # 追加式轮次摘要（有上限，如 50 条）
    baseline_snapshot: dict | None   # 当前轮修复前的 FilmPlan 序列化，cycle 结束即清空
    pending_round: dict | None       # round_plan + round_id + expected_revision
    rebuild_from: str | None
    stop_reason: str | None
```

容量约束：`baseline_snapshot` 每个 cycle 只持有一份 FilmPlan；`history` 与 `open_findings` 有上限；完整 patch 正文不重复存放在 `history` 中（只存 digest 与摘要）。

### 8.3 图节点与路由

```mermaid
flowchart TD
    A["AUDIT_QUALITY<br/>确定性审查 + LLM 审查"] --> B["Finding 归一化 / 指纹 / 码表路由"]
    B --> C{"存在待复审的 pending_round?"}
    C -- 是 --> D["复审对比：按指纹分类 resolved / persistent / introduced"]
    D --> E{"裁决结果"}
    C -- 否 --> F["Repair Planner：按最早可行动阶段生成 round_plan"]
    E -- "通过 / 转人工" --> G["原有审计决策出口"]
    E -- 提交并继续 --> F
    F --> H["写入 repair_state.pending_round"]
    H --> I["REPAIR_EXECUTE：调用执行器 / 生成并校验 patch / 事务提交"]
    I --> J{"rebuild_from 是否为空?"}
    J -- "是：convert_prompt" --> A
    J -- "否：split_video / segment_shot / parse_script / rebuild" --> K["阶段重建：rebuild_from 阶段节点 → 下游 → ROUTE_MODEL → LOOP_CHECK"]
    K --> A
```

- **审计节点**：只做审查、归一化、复审裁决与规划；不直接调用修复执行器。待复审的 `pending_round` 存在时先做复审，再决定是否继续。
- **`REPAIR_EXECUTE` 节点（新增）**：读取 `pending_round`，按批次调用规则执行器或 LLM 执行器、校验 patch、事务提交、生成 diff 摘要；若为纯 `rebuild` 轮次则跳过 patch 直接写 `rebuild_from`。
- **重建起点**：

  | 本轮修改的阶段 | `rebuild_from` |
  |---|---|
  | `convert_prompt` | 无（提示词 patch 不影响 `route_plan`，直接回 `AUDIT_QUALITY`复审） |
  | `split_video` | `CONVERT_PROMPT` |
  | `segment_shot` | `SPLIT_VIDEO` |
  | `parse_script` | `SEGMENT_SHOT`（已确认：replace-only patch 只替换已有元素文本，不改角色/场景/道具元数据，无需 `GENERATE_ASSETS` 刷新资产锚点） |
  | `rebuild` 动作 | `spec.stage`（如 `SCRIPT_SCENE_NOT_COVERED` → `SEGMENT_SHOT`） |

- 现有 `fidelity_rebuild_pending` / `fidelity_rebuild_from` / `fidelity_reaudit_pending` 泛化并重命名为 `rebuild_pending` / `rebuild_from` / `reaudit_pending`，决策路由复用 `decide_after_audit` 现有出口。
- **预算先于图循环上限**：每次审计节点重入先判定 `repair_state.budget`，超限直接 `NEEDS_HUMAN` 并写入明确 `stop_reason`；修复驱动的节点重入只计入 `repair_state.round_index`，不重复计入 `node_max_loops` / `global_max_loops`，图循环上限仅作兜底。
- **时间与 token**：耗时按 `started_at`（wall clock）跨节点累计；token 优先取 Provider usage 回调，缺失时按字符估算并在账本标记 `estimated=true`；超限在当前动作边界停止。

### 8.4 复审匹配与裁决

- **匹配**：复审得到的新 Finding 经归一化后，与 `pending_round` 的目标指纹（或 `open_findings`）按 `fingerprint` 匹配：
  - `resolved`：旧指纹消失，或同指纹严重度严格降低（降级）；
  - `persistent`：同指纹仍存在且严重度未降低；
  - `introduced`：新出现的 `blocking` 指纹，按引用范围分桶：
    - `introduced_in_target`：落在本轮 `target_refs ∪ closure` 内；
    - `introduced_in_rebuilt`：落在 `rebuild_from` 下游重建产物内（无重建时为空），记为 `rebuild_side_effect`；
    - `introduced_outside`：落在授权范围与重建范围之外。
- **确定性检查先行**：每个码的 `deterministic_checks` 先于 LLM 复核执行；目标 `resolved` 必须同时满足确定性检查通过且复审不再报告同指纹阻断项。
- **LLM 复核**：与修复使用独立 prompt/配置；要求引用新产物中的逐字摘录作为证据；不支持的任何论断不计入 `resolved`。审计模型与 prompt 版本记录在案。

| 复审结果 | 行为 |
|---|---|
| 目标全部 `resolved`，且无 `introduced_in_target` / `introduced_outside` | 提交本轮（`baseline_snapshot` 更新为新状态，清 `pending_round`）；若 `open_findings` 无 `blocking` 且无待处理项 → `passed`；存在 `rebuild_side_effect` 或残余 `warning` → 进入下一轮（预算允许） |
| 目标部分 `resolved`，无倒退、无越界新增 | 提交，进入下一轮继续处理 `persistent` 项（受单指纹尝试上限约束） |
| 出现 `introduced_in_target` / `introduced_outside`，或目标严重度升高 | 回滚到 `baseline_snapshot`，记录失败原因；同指纹连续两轮无变化或尝试达上限 → 转人工 |
| `introduced_in_rebuilt`（`rebuild_side_effect`） | 不回滚；并入 `open_findings` 作为下一轮输入（预算照常计入） |
| 同一指纹连续两轮未变化 | 停止自动重试，转人工 |
| 预算耗尽或无任何可执行动作 | 停止并转人工 |

- **回滚**：从 `baseline_snapshot` 恢复 `FilmPlan` 并刷新 `DomainState` 视图，生成新的 revision（不复用旧 revision 号），清 `pending_round`，账本记录 `outcome=rolled_back` 与失败摘要。

---

## 9. 预算、历史与人工介入

### 9.1 预算

| 预算项 | 建议默认 | 说明 |
|---|---|---|
| `max_rounds` | 3 | 单个修复周期轮次上限 |
| `max_actions` | 12 | 单周期动作总数上限 |
| `max_attempts_per_finding` | 2 | 单指纹自动修复次数上限（按 fingerprint 记账） |
| `max_elapsed_seconds` | 可配置 | 跨节点 wall clock 累计 |
| `max_tokens` | 可配置（建议 20000） | 审计 + 修复 LLM 调用合计；缺失 usage 时按估算并标记 |

超出 `node_max_loops` 等图级限制只作为兜底；修复周期是否继续由 `repair_state.budget` 决定。

### 9.2 修复历史

`ledger[fingerprint]` 维护：

```json
{
  "code": "PROMPT_SOURCE_ACTION_LOST",
  "target_refs": ["frag_001"],
  "attempt": 1,
  "executor_kind": "llm",
  "executor_ref": "llm:convert_prompt",
  "patch_digest": "sha256:…",
  "patch_summary": {"prompt": "…前 80 字…"},
  "outcome": "resolved | persistent | rolled_back | failed",
  "failure_reason": "deterministic_check_failed:source_action_anchor_present",
  "round_index": 1
}
```

下一轮只向执行器注入精简失败摘要（最多最近 2 次：码、目标、patch 摘要、失败原因），避免重复相同 patch。`finding_id` 仅单次审计内有效，不得作为历史或尝试计数的键。

### 9.3 人工介入

- 预算耗尽、连续无进展、越界新增或回滚后生成人工上下文，至少包含：
  - 未解决 Finding 清单（码、目标、证据、期望）；
  - 已尝试 patch 摘要与失败原因（来自 `ledger`）；
  - 当前 `stop_reason` 与建议（`REPAIR` / `RETRY` 重开一轮 / `APPROVE` / `CONTINUE` 接受当前产物 / `ABORT` 中止）。
- 人工明确选择 `REPAIR` / `RETRY` 时：仅对未解决指纹重置 `attempt`，开启一个新的有界周期（清 `baseline_snapshot` 与 `pending_round`，保留 `history` 追加记录）；每个周期仍受预算约束，再次无进展则再次拦截，禁止无限循环。
- 人工选择接受当前产物时：清空 `repair_state` 的临时快照，保留账本与审计记录供追溯。

---

## 10. 与现有架构的衔接

| 现有能力 | 衔接方式 |
|---|---|
| `SemanticFinding` / `ReviewDimension` | 阶段 1 重定义为 Finding 契约（`target_refs` 替代 `output_refs`，新增 `finding_id` / `expected` / `source`，移除 `repair_hint`）；调用点同步更新 |
| `RuleType` / `IssueCode` / 忠实度码 | 阶段 1 并入 `FindingCodeSpec` 码表：`RuleType` 成员值改为 canonical 大写并同步更新 prompt、修复分支与测试；忠实度码原样登记 |
| LLM 审查器 | 阶段 1 增加结构化依据上下文与输出 schema，删除 `llm_<type>_<fragment_id>` 合成码，校验与投影见 §6 |
| `ReflectionPlan` / `RepairAction` | 增加 `target_stage`、`target_refs`、`executor_kind`、`executor_ref`、`finding_ids`；规划逻辑改由 spec + `resolve_route` 驱动 |
| `RepairExecutorRegistry` | 查找键改用 `executor_ref`；新增按阶段注册 `llm:<stage>`；提交通道扩展到五类产物；授权范围按闭包计算 |
| `run_repair_loop` | 作为确定性快路径保留到阶段 3；阶段 4 账本并入 `RepairState` 并移除审计节点内专用循环 |
| 阶段重建机制 | 复用并泛化 `fidelity_rebuild_pending` / `_from` / `_reaudit_pending` 为 `rebuild_pending` / `rebuild_from` / `reaudit_pending`，归入 `RepairState`；`SCRIPT_SCENE_NOT_COVERED` 特判改为码表 `rebuild` 动作 |
| `REPAIR_EXECUTE` 节点 | 新增，挂在 `AUDIT_QUALITY` 之后（见 §8.3） |
| 质量审计 LLM | 审计算子与修复算子使用独立 prompt 与配置，两者模型/prompt 版本写入观测数据 |
| `DomainState` / 检查点 | 新增 `repair_state` 并替换旧反思/收敛字段；检查点恢复依赖 `round_id` + `expected_revision` 保证幂等（§7.4） |
| 质量门禁 | 忠实度阻断 Finding 与主质量 Finding 共用归一化、路由解析、`RepairState` 账本与收敛判定（阶段 4 完成账本并入，阶段 5 完成 legacy 下线） |
| `repair_params` 阶段修复分支 | 阶段 1–4 只承接尚未迁入 registry 的 `rule` 码（迁移期映射表）；阶段 5 删除分支与映射表 |

---

## 11. 观测与审计

- `audit_report.metadata` 只写摘要：每轮 Finding 码与指纹列表、动作 `executor_kind` / `executor_ref` / 目标、patch digest 与摘要、修复前后分数与 Finding 变化、是否回滚及原因、token（含是否估算）、耗时、审计与修复的模型/prompt 版本、最终 `stop_reason` 与终止形态（自动通过 / 预算耗尽 / 转人工）。
- 完整账本保留在 `DomainState.repair_state`（随检查点持久化），报告不嵌入完整 patch 正文；引文长度与摘录字段设上限。
- 统计口径：`UNCLASSIFIED` 占比、rule 覆盖占比、`semantic` 修复复审消除率、误回滚率、平均轮次与 token，用于校验阶段交付效果。

---

## 12. 落地阶段与验收

1. **词表与契约**
   - 范围：`FindingCodeSpec` 码表；既有码 canonical 迁移；删除合成码；Finding 契约改造与指纹派生；归一化与 `resolve_route`；审计上下文与输出 schema；`BasicViolation` 投影。
   - 验收：码表唯一性与路由覆盖测试；乱码/漏码全部落入 `UNCLASSIFIED`；复审改写措辞指纹不变；无空码进入修复路径；全量测试更新并通过。
2. **控制流骨架 + `convert_prompt` LLM 修复**
   - 范围：`RepairState` 与 `REPAIR_EXECUTE` 节点；3 个 `semantic` 码；`convert_prompt` patch schema 与执行器；事务提交/回滚；复审匹配与裁决；`AUDIT_QUALITY → REPAIR_EXECUTE → AUDIT_QUALITY` 自环；配置开关（默认 `auto`：仅配置了可用 LLM 时启用）。
   - 验收：脚本化 fake LLM 用例覆盖成功、残余、回退、越界、陈旧 revision、超预算、检查点恢复幂等；未配置 LLM 时不发起修复并走人工。
3. **重建扩展 + `split_video`**
   - 范围：泛化 `rebuild_pending` / `rebuild_from` / `reaudit_pending` 与路由；`split_video` 边界 patch 与闭包；`rebuild_side_effect` 分桶；预算先于图循环上限判定；持久化耗时与 token 计量。
   - 验收：`split_video` 修复后重建 `convert_prompt` 并复审；重建噪声不触发误回滚；跨检查点恢复不重复应用。
4. **`parse_script` / `segment_shot` 与忠实度并入**
   - 范围：replace-only patch 扩展到两阶段；确认 `parse_script` 重建起点（结论：资产锚点不依赖元素文本，不包含 `GENERATE_ASSETS`）；`run_repair_loop` 账本并入 `RepairState` 并移除节点内专用循环。
   - 验收：现有忠实度用例经新账本全部通过；上游 patch → 下游重建 → 复审端到端通过；无第二套反思账本。
5. **统一路由与 legacy 下线**
   - 范围：规则码迁入 registry 执行器；删除 `repair_params` 修复分支、迁移期映射表及 `quality_repair_fingerprint` / `quality_repair_stagnant_rounds` 等旧字段；质量门禁统一路由。
   - 验收：代码中不再存在第二套修复账本与 legacy 码匹配分支；全量测试、lint、类型检查与端到端场景通过。

---

## 13. 风险与策略

| 编号 | 风险/决策点 | 策略 |
|---|---|---|
| R1 | LLM 修复成本与延迟 | 先规则后模型；仅存在可行动 Finding 且码为 `semantic` 时调用；轮次、动作、耗时、token 全部计入预算；重建阶段的 LLM 成本同样计入 |
| R2 | LLM 审查与修复的稳定性 | 受约束 patch + 独立复审 + 码级确定性检查 + 锚点证据要求 + 快照回滚；不接受无进展重试；规则码由 LLM 报出时仍由规则执行器校验证据与目标 |
| R3 | 数据注入风险 | 源剧本与产物严格作为数据输入，系统指令与数据分隔；输出强 schema 校验；evidence 摘录逐字校验并限长；patch 不接受外部 URL、工具调用或指令性文本 |
| R4 | 与 Pro 的能力边界 | 社区版只提供通用链路与 Provider 接口，不引入专用模型或外部编排依赖 |
| R5 | 是否默认启用 LLM 修复 | 配置项 `ShotConfig.repair_llm_mode`（概念名 `repair.llm_mode`），默认 `auto`：仅在配置了可用 LLM 且 Finding 为 `semantic` 码时启用，否则规则修复后直接转人工 |
| R6 | 上游 patch 引发下游全量重建的噪声误回滚 | `introduced` 按引用范围分桶：仅 `target` 内倒退或 `outside` 越界触发回滚，重建下游的新问题记为 `rebuild_side_effect` 进入下一轮 |
| R7 | 跨节点/恢复的幂等与陈旧检查 | `pending_round.round_id` + patch 摘要 + `expected_revision`（`FilmPlan.revision`）；已提交轮次跳过应用仅补路由 |
| R8 | token 计量缺失导致预算失效 | 优先 Provider usage；缺失时按字符估算并标记 `estimated=true`；超限在动作边界停止并转人工 |
| R9 | `parse_script` 重建起点 | 已按资产契约确认：`parse_script` patch 只改既有元素文本，不触碰角色/场景/全球元数据；资产规划不读取元素文本，因此 `rebuild_from=segment_shot` 不包含 `GENERATE_ASSETS`（若未来 patch 扩展修改角色/场景/道具元数据，需重新评估） |
