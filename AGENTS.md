# AGENTS.md

## 🚨【强制执行】机器原生代码工程规范 (Mandatory Standards)

所有 Agent 在执行本项目的任何代码开发、修改、重构或调试任务前，**必须首先阅读并严格遵守**：
👉 [`docs/design/agent_centric_coding_standards_20261008.md`](docs/design/agent_centric_coding_standards_20261008.md)

### 状态与适用范围
- 该规范保留 `1.3-draft` 状态：内容已经复核，工具链配置与集成验证尚待完成。Agent 按适用条款执行与评审，不能据此声称全仓门禁、接口改造或 CI 已落实。
- 本仓 `pyproject.toml` 仍声明 Python `>=3.9`；草案的 Python 3.10+ 是待迁移目标，不授权升级依赖或变更兼容性。
- 语言要求只适用于对应语言；异步、摘要与幂等条款只适用于有关接口/流水线。先核对本仓现行契约与实现；冲突须列明并按当前任务授权处理，不在无关任务中批量改造业务。
- 先读取目标代码与契约，用本仓实际命令做受影响验证；分别报告规范目标、已配置检查、实际运行结果和缺口。不得为消除报错削弱断言，也不得用草案推翻已批准的业务契约。
### 核心硬性红线：
1. **补丁与替换稳定性**：严禁逗号级联表达式；基于符号定义与目标代码块上下文锚定，严禁孤立依赖绝对行号；严格区分构建衍生品与可维护源码。
2. **强类型与防御式编程**：TypeScript 开启 `strict: true`，禁止显式/隐式 `any`；Python 采用 3.10+ 原生类型标注与 `Pydantic V2` 严控边界；`MappingProxyType` 仅为动态只读视图，不得单独充当不可变快照。
3. **机器自愈诊断**：遵循 RFC 9457/6901，数组成员使用稳定持久 `entityId` 标识；修复写入必须携带基准 `revision` / `targetDigest` 实行原子乐观锁校验。
4. **异步流水线与终态不可逆**：异步受理必须先持久化并遵守统一响应契约（202 必须带 `Location` 与标准响应体）；Worker 回写必须同操作校验当前 `attempt_id` 与允许源状态（`status = 'running'`）并检查影响行数；终态（`succeeded` / `failed` / `cancelled` / `expired`）不可逆，禁止原地复活。
5. **有限期幂等与恢复窗口**：客户端首次提交必须生成 `X-Idempotency-Key` 请求头并持久化；运行中任务映射不得过期；仅在有效窗口内复用原 Key 恢复，超窗口必须通过查询或对账确认。
6. **RFC 8785 跨语言规范化摘要**：锁定标准库，建立包含浮点数、负零与 Unicode 排序的共享测试向量。
7. **契约权威与测试隔离**：契约定义行为，测试仅作证据，严禁为消除报错削弱断言或修改契约；按测试类型严格分级隔离。


---

## GitHub Actions cost control

Startup-stage default for metered GitHub-hosted compute is **zero**.

- Prefer local execution on existing Windows/macOS machines or self-hosted runners.
- Never enable, start, dispatch, or re-run metered GitHub-hosted Actions unless the user explicitly approves the estimated cost in the current conversation.
- Any GitHub-hosted workflow expected to exceed 10 minutes, and any Windows/macOS/ARM hosted runner, requires explicit user approval before execution.
- Build and validate locally/self-hosted first; use GitHub Releases/API as the publication surface when practical.
- Diagnose failures locally before any hosted rerun; never use paid CI as an iterative debugging loop.
- A release/deploy request does not implicitly authorize metered Actions.
- Repositories may keep GitHub Actions disabled during startup. Re-enabling Actions is itself a cost-sensitive operation requiring explicit user approval.


## 本地工作区与指令来源
- 在当前 Git checkout 解析仓库根目录（隔离任务可位于其他已登记 worktree）。保护主干、活动任务、本地独有提交、未提交/未跟踪成果与 ignored 产物。
- 当前执行入口是本仓 `AGENTS.md`、实际配置和工作流；独立中央 DevOps 仓库已退役，旧中央路径或历史文档仅作归档背景，不是当前必读项、权限或发布授权。
- 清理前核验精确路径、工作区状态、活动任务、实时远端恢复来源和唯一成果；无法证明闲置或可恢复时保留并列清单。不得全局 reset/clean 或把数据库、媒体、凭据及发布产物当作依赖缓存。
- 分项目创建 `codex/*` 文档或代码分支；不混入其他产品变化。提交前做与变化有关的实际验证和 `git diff --check`，报告测试范围及未执行事项。
- 合并、推送、发布、对外消息与计费变更按用户授权执行；文档引用和历史案例不自动授权这些操作，不自行触发 CI 或生产任务。

## Agent 交接与通知

- GitHub 变更通知由已配置的自动事件通知接管，Agent 不再为任务完成或阻塞另行发送报告邮件；事件可能延迟，不能据此推断任务已完成。
- 完成或阻塞时仍在原任务会话交接：仓库/任务、精确 SHA 或产物摘要、PR、测试证据、未执行检查、阻塞及下一步。未产生 GitHub 事件的本地失败也必须在原会话报告，不等待事件通知。
- 交接只含脱敏证据，不包含秘密、原始敏感日志或用户/业务私密数据；分别记录本地验证、远端 CI、合并与部署状态。通知不代表代码验收、合并或发布批准，不扩大现有权限，也不新增邮件脚本、hook 或 workflow。
