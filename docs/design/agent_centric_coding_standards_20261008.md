---
title: 机器原生代码工程规范 (Agent-Centric System Standards)
source: docs/design/agent_centric_coding_standards_20261008.md
type: design
status: draft
version: "1.3-draft"
created: 2026-10-08
updated: 2026-10-11
owner: astra
project: astra_gateway
review_status: 复核完成（已补回幂等键生成与传递约定，待工具链配置与集成测试验证后转正）
---

> 本仓适用说明（2026-10-11）：来源为 Astra Gateway 2026-10-08 编码规范、2026-10-09 的 1.3-draft 复核稿；在本项目内保留草案状态与历史来源。语言/接口条款按本仓实际模块与已批准契约适用，工具链和集成验证未完成，不能把规范目标当作已实施能力。本次只整理文档入口，未修改业务代码、依赖或 CI。

# 机器原生代码工程规范 (Agent-Centric System Standards)

> **当前版本**：v1.3-draft
> **适用范围**：Astra Gateway、AIService、SmartBaby 及全链路协同 Agent / 自动化流水线
> **制定宗旨**：本规范以 Agent 为主要开发、验证和维护主体，不以人类阅读审美为优化目标。在正确性、契约兼容性和可恢复性约束下，优先降低 Agent 端到端变更成本（包括检索、理解、生成修改、执行验证、返工和故障恢复），提高定位、修改和验证成功率。命名、注释、模块与抽象，以其提供的有效语义信息和可验证收益判断价值。

---

## 一、核心工程原则 (Foundational Engineering Principles)

### 1. 结构透明性与补丁应用稳定性 (Structural Clarity & Patchability)
- **代码格式化工具强制执行**：源码必须由统一的格式化工具（Python: Ruff / Black；TypeScript: Prettier / Biome）格式化入库。禁止将多个独立语句挤在同一行；允许单个复杂表达式合理跨行。
- **补丁与替换稳定性**：
  - 源码结构必须最大化行级差异（Diff）可读性与补丁应用稳定性，严禁使用逗号运算符进行语句级联（如 `a(), b(), c()`）；
  - Agent 在执行代码修改时，优先基于符号定义、结构上下文或目标上下文块进行锚定，严禁孤立依赖绝对行号；
  - **构建衍生品与生成代码边界**：对具有明确生成源和可重复生成命令、且不承载独立维护逻辑的构建衍生产物（如 Protobuf/OpenAPI 生成 stub、打包压缩产物），禁止直接手工修改，必须通过修改上游源定义文件或生成配置重新生成；对于仅供脚手架初始化的代码或数据库迁移脚本草稿（如 Alembic autogenerate），一旦纳入源码仓库版本控制并承担独立业务逻辑，允许且必须进行后续维护与修改。

### 2. 行为局部性与合理模块边界 (Locality of Behavior & Modular Boundaries)
- **按能力组织高内聚单元**：默认将共同演进的逻辑（Schema、校验规则、核心变换流水线）物理聚拢在邻近模块中，减少跨文件跳跃与上下文碎片化消耗。
- **正当边界条件**：一个业务能力模块可包含多个文件。仅在满足以下条件时建立物理分层或独立模块：
  1. 存在需要多方遵守的稳定外部契约（契约必须单源定义，禁止复制副本）；
  2. 存在需要独立管理生命周期的资源（如 DB 连接池、网络会话）；
  3. 存在需要被不同领域复用或独立置换的基础组件；
  4. 存在独立的测试与验证需求。
- **消除空转抽象**：严禁没有任何约束价值或业务语义、仅仅转发参数的样板胶水层（纯透传 Facade/DTO）。
- **单向无环依赖**：模块公开入口与依赖方向必须严格单向声明，严禁模块间循环依赖。

### 3. 数据导向与计算边界 (Data-Oriented & Pure Computation)
- **领域计算纯函数化**：业务领域规则计算默认采用纯函数与不可变数据传输；输入不可变数据，输出不可变数据，严禁通过隐藏副作用篡改外部状态。
- **显式 I/O 边界**：所有网络 I/O、磁盘持久化、时钟调用与外部状态突变必须收拢在明确的服务边界与适配器中，不得散落于领域变换逻辑内。
- **局部构建例外**：允许在纯函数内部进行局部临时数据组装（只要不向外泄露可变引用别名）；对超大规模流式数据处理，允许在显式资源管理上下文中进行受限的原地操作。

### 4. 契约定义行为，自动验证提供证据 (Contracts as Laws, Tests as Evidence)
- **解除测试自证陷阱**：严禁以“测试通过”作为行为正确性的自循环定义。系统预期行为由**版本化的接口契约、领域不变量（Invariants）与业务验收条件**权威定义；自动化测试与静态检查仅作为满足契约的验证证据。
- **契约变更受控**：业务行为变更必须同步更新契约定义及其关联验证。严禁为消除测试报错而盲目削弱断言、跳过测试项或擅自篡改既有契约。
- **证据链完整性**：验证通过必须以实际执行报告为准，包含明确的执行用例数、覆盖范围、零失败与零异常跳过；单纯的 `Exit Code 0` 不能代替对全部必要断言项的检查。

---

## 二、语言级强类型与防御式编程规约

### 1. TypeScript 严格类型与异步规范
- **类型系统边界**：
  - 开启 `strict: true`；禁止显式或隐式 `any`（CI 门禁强制通过 `@typescript-eslint/no-explicit-any` 与 `tsc --noEmit` 拦截）。外部未受信任数据在边界处声明为 `unknown`，必须通过类型收窄（Type Guard）或运行时 Schema 校验后方可转为强类型；
  - 严禁滥用无防护的 `as` 类型断言；第三方库的不安全或松散类型必须在适配层封装隔离，严禁向领域层核心扩散。
- **不可变语义澄清**：
  - 理解 TypeScript 的 `readonly` 仅提供编译期检查，并不提供运行期不可变保证，且 `readonly items: T[]` 不会深层防御其内部元素的属性修改；
  - 领域核心传输对象应使用深层冻结（`deepFreeze`）或确立所有权隔离原则。
- **Promise 生命周期管理**：
  - 严禁未处理的 Promise 悬空；所有异步任务必须明确归属：
    1. 使用 `await` 显式同步；
    2. 返回 Promise 交由调用链上层继续编排；
    3. 通过 `Promise.all` / `Promise.allSettled` 进行受控的并发聚合；
    4. 明确交由具备生命周期和异常兜底的后台任务管理器。
  - 严禁空 `catch` 块；禁止仅为了通过 linter 告警而吞掉错误。

### 2. Python 强约束与事务规范
- **静态类型与代码规整**：
  - 采用 Python 3.10+ 原生语法，全量标注 Type Hints；通过 `mypy --strict` 与 `ruff` 进行严格静态门禁。
- **Pydantic V2 契约边界**：
  - 外部边界请求与响应实体继承 `BaseModel`，属性采用 `Field(...)` 严格限定约束与单位说明；
  - 内部实体默认开启 `model_config = ConfigDict(extra="forbid")` 严防未知属性污染；
  - 内部高频、无外部反序列化需求的流水线计算，允许使用原生 `dataclass(frozen=True)` 避免非必要的运行时校验性能消耗。需明确：Python 原生 frozen 属性仅限制字段重新赋值，不保证递归不可变。集合字段应采用满足所需不可变语义的表示，或实施严格的所有权隔离；容器内的嵌套成员也必须满足同一要求。`MappingProxyType` 仅提供动态只读视图，不得单独视为不可变快照；使用时必须同时保证底层映射及其嵌套可变值不会被其他引用修改。
- **数据库事务与锁纪律**：
  - 事务所有权明确，使用显式上下文管理器控制提交边界；
  - **严禁持锁等待外部 I/O**：在已持有数据库事务、数据库锁（如行级排他锁）的代码段内，绝对严禁发起任何外部 HTTP 请求、大模型调用或长耗时计算；必须在事务外完成外部计算后再开启事务写入。

---

## 三、机器自愈型结构化诊断协议 (Self-Healing Machine Diagnostics)

为使下游 Agent 能够在异常发生时基于机器可判定的证据实施自动修复，错误诊断必须结构化表达，遵循 RFC 9457 语义与 RFC 6901 指针标准。

### 1. 结构化错误协议 Schema
```json
{
  "type": "https://api.astra.internal/errors/SCHEMA_VALIDATION_FAILED",
  "title": "Schema Validation Failed",
  "status": 422,
  "errorCode": "FIELD_VALUE_INVALID",
  "schemaVersion": "smartbaby.parent-media@3",
  "targetDigest": "sha256:7f83b1657ff1fc53b92dc18148a1d65dfc2d4b1fa3d677284addd200126d9069",
  "revision": 3,
  "diagnostics": [
    {
      "pointer": "/target/plan/pages/1/visualPrompt",
      "entityId": "page_id_7a8b9c",
      "reason": "visualPrompt violates safety boundaries: eye exposure risk",
      "expected": { "contains": "safe indirect lighting" },
      "recoverable": true
    }
  ]
}
```

### 2. 诊断与自愈关键规则
1. **相对根与目标指纹绑定**：`pointer` 必须指明其所相对的文档根节点；诊断响应必须回传被校验目标的 `targetDigest` 与 `revision`。
2. **指针与业务实体双重寻址（Pointer + entityId）**：
   - 数组项容易因增删位移导致数字索引漂移，因此对数组成员的定位必须同时包含 RFC 6901 `pointer`（当前物理索引）与稳定的业务持久标识 `entityId`（如 `page_id_xxx`、`charId:tongtong`，严禁使用随位置重排变动的 `pageNumber` 作为 entityId）；
   - 若上游 Agent 发现物理索引与实体主键不一致，必须以 `entityId` 为准重新定位或发起冲突重拉取。
3. **修复写入的版本前置校验（Optimistic Version Verification）**：
   - 诊断回传包含 `targetDigest` 与 `revision` 作为版本基准（Base Revision）；
   - 上游 Agent 提交针对诊断的修复请求时，**必须携带该基准 revision / targetDigest**；
   - 服务端写入端必须执行原子条件更新（如 `UPDATE ... WHERE id=X AND revision=BaseRevision`）核验基准版本；
   - 若基准版本已失效，服务端必须返回 HTTP 409 Conflict 并拒绝写入，要求重新拉取最新实体重新诊断，严禁仅凭 `entityId` 绕过版本检查盲目覆盖新修改。
4. **非字段类错误的表示**：上游系统配额不足、连接超时等系统级错误，严禁构造伪造的 JSON Pointer，必须通过顶层 `errorCode` 与分类标签标示。

---

## 四、长耗时异步流水线与幂等恢复协议 (Async Pipeline & Idempotency)

长耗时任务（如多页绘本规划、图像渲染、音视频处理）必须具备防击穿、防重试污染与端到端可恢复能力。

### 1. 异步受理与状态机转移
- **状态单向流转矩阵**：
  $$\text{queued} \longrightarrow \text{running} \longrightarrow \{\text{succeeded} \mid \text{failed}\}$$
  以及可选的中间取消与超时终态：$\to \{\text{cancelled} \mid \text{expired}\}$。
- **持久化优先于受理返回与标准响应契约**：
  - 服务端在返回 `HTTP 202 Accepted` 前，必须将任务记录及其实施意图通过数据库事务持久化；
  - 严禁仅依赖进程内内存协程进行裸调度；建议使用基于数据库的任务队列表或 Transactional Outbox 模式，杜绝任务“已返回但未落库”的双写空隙；
  - **标准异步响应契约**：202 Accepted 响应必须包含标准的响应头 `Location: /api/v1/tasks/{task_id}` 以及确定性响应体：
    ```json
    {
      "task_id": "tsk_20261008_abc123",
      "status": "queued",
      "poll_url": "/api/v1/tasks/tsk_20261008_abc123"
    }
    ```
    所有 Agent 必须统一遵守该契约，消除异构轮询路径歧义。
- **任务终态、Attempt 重试与租约恢复**：
  - **明确终态边界**：严格区分单次执行尝试（`execution_attempt`）失败与任务最终失败。仅当错误可重试、重试预算未耗尽且任务未取消或过期时，任务才进入下一次 attempt；不可重试错误可以直接进入终态 `failed`，无需耗尽重试次数。重试过程统一保持 `running` 状态并配合 `execution_attempts` 记录表达，避免虚增状态机转移；
  - **终态不可逆**：任务终态包括 `succeeded`、`failed`、`cancelled`，以及启用时的 `expired`，一经写入即为不可变硬边界，均不可原地复活；若后续发起重试，必须新建独立的新任务记录并关联 `parent_task_id`；
  - **租约心跳与所有权接管**：长耗时 Worker 必须定期刷新租约心跳。Worker 异常崩溃导致租约超时后，接管机制必须分配递增的新 `attempt_id`；
  - **Worker 回写条件与终态防护**：Worker 对任务状态及结果的提交，必须在同一次原子操作中校验当前有效的执行身份和允许的源状态；采用租约时，还必须按协议校验执行所有权是否有效。已进入终态的任务不得接受 Worker 后续状态或结果覆盖。条件更新影响行数必须被检查，未匹配时视为提交被拒绝，不得降级为无条件写入。示例：
    ```sql
    UPDATE tasks
    SET status = 'succeeded',
        result = :result
    WHERE task_id = :task_id
      AND current_attempt_id = :attempt_id
      AND status = 'running';
    ```
    （说明：该示例展示 attempt 与源状态条件。实际实现还需包含其采用的租约、版本或等价所有权条件。如已有数据库约束或统一状态迁移函数提供等价保护，必须明确遵循，禁止让不完整的 SQL 成为默认实现）；
  - **收窄 CAS 承诺范围**：CAS 状态更新仅能保障状态机流转原子性与防过期回写，无法自动保证分布式下游外部副作用（如第三方 API、资金扣费、消息推送）不重复发生；涉及外部副作用的操作必须依赖副作用流水账本幂等机制。

### 2. 幂等性多层防护（三层隔离）
1. **请求接入层幂等（Request Idempotency）**：
   - **幂等键生成与传递**：对要求请求幂等的接口，客户端必须在首次提交前生成唯一幂等键，通过请求头 `X-Idempotency-Key` 传递，并持久保存该键及恢复所需的请求信息。在有效恢复窗口内，同一逻辑请求的自动重试必须复用原 Key 和语义相同的业务 Payload；新的独立业务操作使用新的 Key。超过已知恢复窗口时，遵循本节的查询与对账规则，不得自动换 Key 重跑；
   - **有限期保留窗口**：幂等保证具有明确的保留窗口。任务处于非终态期间，其幂等映射不得过期失效；任务进入终态后，至少继续保留协议规定的恢复窗口。TTL 的起算点、清理条件和过期行为必须由接口契约明确规定；
   - **客户端恢复与重试纪律**：客户端仅可在已知有效的恢复窗口内，使用原 Key 自动重新提交。遇到网络中断、网关 504 或无响应头情况，若无法确认恢复窗口仍然有效，客户端必须通过状态查询或业务对账确认结果，不得将再次提交视为无条件安全的恢复方式；严禁盲目生成新 Key 重跑；
   - **服务端承诺与窗口声明**：服务端应在成功受理时返回或明确说明幂等有效期；对首次响应完全丢失的情况，接口契约应公布客户端可使用的最小保证窗口；
   - **规范化比较口径与过期处理**：
     - “同 Payload”比较必须在服务端完成结构规范化后进行，且必须明确比较字段范围：仅提取业务核心 Payload 计算摘要，明确剥离非幂等元数据（如 `trace_id`、`client_timestamp`、请求签名等）；
     - 过期 Key 的处理方式必须在接口契约中确定，不能由不同 Agent 自行选择：若过期 Key 允许创建新请求，必须明确其不再具有原请求恢复语义；若要求服务端拒绝过期 Key，则必须保留足以识别过期 Key 的记录或等价机制，不能在彻底删除信息后仍宣称能够识别并拒绝旧 Key；
   - 存储层通过 `UNIQUE (principal, idempotency_key)` 保障：有效窗口期内同 Payload 幂等重放已有任务/返回历史响应，异 Payload 抛出 **HTTP 409 Conflict**。
2. **执行层并发防护（Execution CAS）**：
   - Worker 认领工单必须执行 CAS 状态检查（如 `UPDATE tasks SET status='running', worker_id=X WHERE task_id=Y AND status='queued'`）；
   - CAS、版本及执行身份校验用于阻止非法状态迁移、重复结果提交与过期执行者回写；计算及外部调用仍可能因恢复而重复发生，不能据此宣称不会重复计算。
3. **副作用层幂等（Side-Effect Ledger）**：
   - 涉及计费扣费、资产创建等不可逆操作，必须持有独立的业务流水唯一键，严禁单凭外层任务 ID 假设下游具备幂等性。

### 3. RFC 8785 跨语言规范化摘要规则 (Canonical Digest)
- **输入摘要定义**：跨阶段流水线（Stage A -> Stage B）输入数据的 `targetDigest` 为该对象规范化后的 SHA-256 散列：
  $$\text{targetDigest} = \text{SHA-256}(\text{CanonicalJSON}(\text{target}))$$
- **严禁将普通键排序 JSON 库与 RFC 8785 库混用**：
  - **差异事实**：通用键排序库（如 Python `canonicaljson`）底层通常仅采用 `json.JSONEncoder(sort_keys=True)`，其浮点数表示（如 `1.0` 保留为 `1.0`，而 RFC 8785 规定必须规范化为整数 `1`）、科学计数法处理以及 Unicode 键排序规则（UTF-8 字节序 vs RFC 8785 要求的 UTF-16 码元顺序）与 RFC 8785 存在本质差异，会导致跨语言跨端摘要计算不一致；
  - **实现库强制锁定**：Python 端必须锁定经过 RFC 8785 严格一致性验证的标准库（如 `rfc8785`），严禁使用普通 `sort_keys=True` 库或自研未校验序列化器；TypeScript 端使用兼容 RFC 8785 的标准实现库；
  - **跨语言向量强制验证**：跨语言、跨端序列化流水线必须维护共享测试向量集（Test Vectors），强制覆盖浮点数整数化（`1.0 -> 1`）、负零（`-0.0 -> 0`）、超长浮点、极端科学计数法以及非常规 Unicode 字符键排序的差分一致性测试；
- **数值与编码对齐**：
  - 跨语言传输的数值必须满足 RFC 8785 范围（IEEE 754 双精度表示）；业务中高精度定点数或大整数（超 JavaScript 安全整数 $2^{53}-1$）必须以字符串表示；
  - 默认值的注入与结构规范化必须在计算摘要之前完成；
- **真实性边界**：`targetDigest` 仅提供数据一致性与抗偶发篡改验证；跨非受信域时必须配合 HMAC / 签名机制提供真实来源证明。

---

## 五、测试分级隔离防线 (Testing Strategy)

根据测试性质采用针对性隔离手段，禁止一刀切。

| 测试类型 | 隔离机制 | 状态清理机制 | 适用范围 |
| :--- | :--- | :--- | :--- |
| **纯领域/单元测试** | 内存环境，无持久化依赖 | 进程退出自动销毁 | 契约解析、纯变换函数、状态机转移纯逻辑 |
| **单连接 DB 集成测试** | 数据库 Savepoint / 嵌套事务 | 测试用例完成显式 Rollback | 标准 CRUD、简单业务逻辑、查询过滤 |
| **多连接 / 并发测试** | 独立物理/逻辑测试库，测试级唯一命名空间 | 测试前后显式清理受影响行 | CAS 竞争、Idempotency 并发 409、锁竞争 |
| **异步队列 / Worker 测试** | 独立测试库 + 隔离队列通道 | 显式 Drain 队列与重置任务表 | 任务认领、超时回收、Outbox 投递与回写 |

- **测试环境安全红线**：集成测试必须配置专属测试数据库 URL（如 `astra_gateway_test`），严禁指向开发库或生产库，防止清理逻辑误删数据。

---

## 六、规则映射与工具链执行字典 (Enforcement Mapping)

> **原则说明**：明确区分“本地自动格式化修复”与“CI 门禁构建阻断”。格式化命令用于生成/修复代码，CI 门禁必须使用带有检测标志（如 `--check`、`--noEmit`）的无副作用检查命令。

| 规则编号 | 规则名称 | 强制级别 | 检查机制 / 工具命令 | 豁免条件与处置方式 |
| :--- | :--- | :--- | :--- | :--- |
| **R-AST-01** | 单行多独立语句禁用 | **BLOCK** | CI: `ruff format --check` / `prettier --check` | 无例外；本地开发允许执行无 `--check` 命令自动修复 |
| **R-AST-02** | 逗号运算符级联禁用 | **BLOCK** | ESLint `no-restricted-syntax (SequenceExpression)` | 仅适用 JavaScript / TypeScript；Python tuple 表达式不适用，无例外 |
| **R-TYP-01** | TypeScript any 禁用 | **BLOCK** | `tsc --noEmit (strict: true)` + `@typescript-eslint/no-explicit-any` | 仅第三方未定义库允许在适配层封装为 `unknown` 并收窄，禁止泄漏至领域层 |
| **R-TYP-02** | Python 裸 dict 传参禁用 | **BLOCK** | `mypy --strict` | 仅外部开放协议接入点允许，需立即经 Pydantic 反序列化 |
| **R-ASY-01** | 异步持久化先于受理 | **BLOCK** | 集成测试断言 | 纯无状态只读快速查询允许同步响应 |
| **R-IDP-01** | 幂等键与防重提交 | **BLOCK** | 数据库唯一索引 + API 集成测试 | 幂等纯读 GET 接口不强制 |
| **R-TXN-01** | 持锁期间外部 I/O 禁用 | **BLOCK** | Code Review / 静态调用链分析 | 严格禁止，无例外 |
| **R-TST-01** | 契约变更伴随验证更新 | **BLOCK** | CI 契约测试套件 | 契约无变更的纯重构需保障既有测试 100% 通过 |

---
*本规范当前为 v1.3-draft 评审稿，待完成工具链配置与集成测试验证后转为生效状态。*
