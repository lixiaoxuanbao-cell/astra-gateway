---
title: 文档索引
source: docs/INDEX.md
type: ops
status: active
version: "2.23"
created: 2026-03-20
updated: 2026-10-14
owner: astra
project: astra_gateway
---

# 文档索引

## 变更记录

| 日期 | 版本 | 变更说明 |
|------|------|----------|
| 2026-10-12 | 2.20 | 登记机器原生编码规范复核草案，明确历史文档引用与当前 Agent 入口，修正现存文档链接；同步本次索引版本与更新日期。工具链实施、邮件安装和产品发布仍分别核验。 |
| 2026-10-07 | 2.21 | 媒体工单契约 v1.1：daemon 自动投递（简报+信封）、`agent/media_worker/` 接单回写 CLI（claim/succeed/fail，含资产校验与测试线守卫）、GEMINI.md 媒体工单流程；43 测试全绿 + 全链路 E2E 通过 |
| 2026-10-07 | 2.20 | 新增媒体工单契约 `design/parent_media_workorder_contract_20261007.md`（测试渲染管线 v4：AIService 异步媒体适配器 + Agent接单回写契约，23 测试全绿） |
| 2026-08-25 | 2.19 | 新增整体部署指南 `agent_deployment_guide.md`（agent 侧资产收编 agent/ 目录，凭证按实例引导 install/bootstrap 分离） |
| 2026-08-25 | 2.18 | 补录飞书文档镜像服务设计 `feishu_doc_mirror_design_20260825.md`（本地 md 唯一事实来源，飞书只读镜像） |
| 2026-08-25 | 2.17 | 新增飞书多维表格 MCP 服务设计 `feishu_bitable_mcp_design_20260825.md`（表格/记录 CRUD + 卡片推送，已实施验证） |
| 2026-08-22 | 2.14 | 恢复指引 v1.3：新增阶段 8.5 开发工具恢复（四套 IDE 重装+默认配置原则，SDK 组件对齐清单，zshrc 精选环境变量块逐条验证而非整体恢复——旧文件含已卸载工具死路径） |
| 2026-08-22 | 2.13 | 恢复指引 v1.2：新增网络代理前置阶段（Clash Verge v2.4.5 安装包 + 完整配置入备份包；无代理则 brew/gh/npm 全不可用，mixed-port 7897） |
| 2026-08-22 | 2.12 | 恢复指引 v1.1：GitHub 访问更正为 gh CLI 路径（本机无 SSH key，原凭证为 gh OAuth token 存钥匙串）；备份包新增面向恢复 agent 的入口手册 `AGENT_RECOVERY_GUIDE.md` |
| 2026-08-22 | 2.11 | 新增 macOS 恢复出厂重建指引 `factory_reset_recovery_guide.md`（8 阶段全流程：依赖→仓库→.env→DB 恢复→服务→Claude Code/hooks/MCP→Antigravity→验证）；hooks 脚本收入仓库 `scripts/claude_hooks/` |
| 2026-07-17 | 2.10 | 新增 Antigravity 接入操作指引 `antigravity_onboarding_guide_20260717.md`（MCP push-back 架构，面向 Antigravity AI agent）；修复 allowed_bots 残留 bug（9 处，迁移 012 遗留，致 register_consumer 全链路 TypeError） |
| 2026-04-27 | 2.9 | 新增测试实施总结报告 `test_implementation_summary_20260427.md`（T016-T019完成，测试覆盖率87%，架构健康度7.0/10） |
| 2026-04-27 | 2.8 | 新增并发回复捕获性能测试报告 `performance_test_report_20260427.md`（8并发10消息/会话，吞吐量9.76任务/秒）和迁移指南 `migration_guide_unified_capture_20260427.md`；更新 CLAUDE.md 进程架构描述；清理旧 RPA 代码到 `.deprecated/` |
| 2026-04-27 | 2.7 | 新增统一捕获功能灰度发布计划 `rollout_plan_unified_capture_20260427.md`（10%→50%→100%灰度，完整监控和回滚方案） |
| 2026-04-27 | 2.6 | 新增 Phase 2 核心捕获服务 QA 验证报告 `phase2_qa_verification_20260427.md`（26测试通过，综合评分89.75/100） |
| 2026-04-27 | 2.5 | 新增 Phase 1 基础设施 QA 验证报告 `phase1_qa_verification_report_20260427.md`（93测试全部通过，覆盖率91%） |
| 2026-04-27 | 2.4 | 新增统一回复捕获架构设计 `unified_reply_capture_design_20260427.md`（解耦输入端/输出端，动态超时，多session并行） |
| 2026-04-27 | 2.3 | **v2.0**: RPA 回复捕获设计优化：turn_duration 心跳检测 + tool_use 代码提取 + 5 类错误分级推送 |
| 2026-04-27 | 2.2 | 新增 RPA 模式回复捕获架构设计 `rpa_reply_capture_design_20260427.md`（JSONL 轮询捕获 + 飞书推送） |
| 2026-04-14 | 2.1 | 新增 CLI Worker 并行处理设计方案 `cli_parallel_chat_design_20260414.md`（单chat串行+不同chat并行） |
| 2026-04-01 | 2.0 | **v4.0.0 发布清理**：删除 archived/（9文件）、issues/（临时）、session_workspace_design v1.0；补充遗漏报告（4文件）；更新 .gitignore（lock/pids/state/plans） |
| 2026-04-01 | 1.38 | 新增 CLI Worker 启动脚本 `start_cli_worker.sh`；完善 scripts 根目录脚本索引 |
| 2026-04-01 | 1.37 | 新增 CLI Worker 集成测试报告 `cli_worker_integration_test_20260401.md`（16测试全部通过） |
| 2026-04-01 | 1.36 | 新增 CLI Worker 实施计划 `cli_worker_implementation_plan_20260401.md`（13 任务，含验收标准）；更新 CLI 模式路由设计至 v2.0（新增实测结论、简化逻辑） |
| 2026-04-01 | 1.35 | 新增 CLI 模式路由设计 `cli_mode_routing_design_20260401.md`（完整复用 RPA 架构，仅替换注入方式，含 ClaudeCLIWorker 实现） |
| 2026-03-31 | 1.34 | 新增 CLI 模式集成实施方案 `cli_integration_implementation_20260331.md`（详尽版，含完整代码、架构分层、渠道规划、4 阶段实施） |
| 2026-03-31 | 1.32 | 整合两份隔离设计文档为最终完整版 v2.0（1069行），含完整 UserService 实现、Alembic 迁移完整代码、Docker Compose 配置、定价分层 |
| 2026-03-31 | 1.31 | 发布终版《Astra Gateway 多租户隔离及安全解决方案》`astra_gateway_multi_tenant_isolation_solution_20260331.md`，归档之前的多维度隔离设计草案 |
| 2026-03-29 | 1.19 | 新增架构审计与技术债务分析报告 `architecture_audit_20260329.md`（28项技术债，综合评分5.8/10） |
| 2026-03-29 | 1.18 | 新增平台化 Session 工作区设计方案 v2.0 `platform_session_design_20260329.md` |
| 2026-03-28 | 1.17 | 新增多会话架构方案 `multi_session_architecture_20260328.md`、CCT 整合方案 `cct_integration_proposal_20260328.md` |
| 2026-03-24 | 1.4 | 新增 `bot_solution_v3_20260324.md`，整合历史文档为统一 Bot 解决方案 |
| 2026-03-20 | 1.1 | 初始索引 |

---

## architecture/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|

## design/

编码规范条目保留草案状态，不能作为工具链已实施的证据。`archived-reference` 行保留旧文档名称，仅供历史查找；文件不在当前 checkout 时不得递归必读或当作现行权威。

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [agent_centric_coding_standards_20261008.md](design/agent_centric_coding_standards_20261008.md) | 机器原生代码工程规范（复核草案） | design | draft |
| [agent_deployment_guide.md](ops/agent_deployment_guide.md) | **Astra 整体部署指南（gateway 代码 + Claude agent 侧）** | ops | **active** |
| [feishu_doc_mirror_design_20260825.md](design/feishu_doc_mirror_design_20260825.md) | **飞书文档镜像服务设计（本地 md → 飞书只读镜像）** | design | **active** |
| [feishu_bitable_mcp_design_20260825.md](design/feishu_bitable_mcp_design_20260825.md) | **飞书多维表格 MCP 服务设计（表格/记录 CRUD + 卡片推送）** | design | **active** |
| [cli_mode_routing_design_20260401.md](design/cli_mode_routing_design_20260401.md) | **CLI 模式路由设计（完整复用 RPA 架构）** | design | **active** |
| [cli_parallel_chat_design_20260414.md](design/cli_parallel_chat_design_20260414.md) | **CLI Worker 并行处理设计（单chat串行+不同chat并行）** | design | **active** |
| [cli_integration_implementation_20260331.md](design/cli_integration_implementation_20260331.md) | **CLI 模式集成实施方案（详尽版）** | design | **active** |
| [astra_gateway_multi_tenant_isolation_solution_20260331.md](design/astra_gateway_multi_tenant_isolation_solution_20260331.md) | **Astra Gateway 多租户隔离及安全解决方案 v2.0** | design | **active** |
| `design/bot_solution_v3_20260324.md` | **Bot 管理与会话路由统一方案 v3.0** | design | archived-reference（当前 checkout 未收录） |
| `design/platform_session_design_20260329.md` | **平台化 Session 工作区设计方案 v2.0** | design | archived-reference（当前 checkout 未收录） |
| `design/multi_session_architecture_20260328.md` | **AI PM 多会话并发架构：PTY vs CLI 方案对比** | design | archived-reference（当前 checkout 未收录） |
| `design/session_project_management_prd_20260330.md` | **Gateway Session 项目管理功能 PRD** | design | archived-reference（当前 checkout 未收录） |
| `design/cct_integration_proposal_20260328.md` | **CCT 与 Astra Gateway 整合方案** | design | archived-reference（当前 checkout 未收录） |
| [unified_pid_window_design_20260326.md](design/unified_pid_window_design_20260326.md) | **PID会话绑定与窗口定位统一流程设计方案（v3.0）** | design | **active** |
| [v3.0_adjustment_plan_20260327.md](design/v3.0_adjustment_plan_20260327.md) | **PID会话绑定v3.0方案调整计划** | design | **active** |
| [test_plan_20260327.md](design/test_plan_20260327.md) | **Astra Gateway 测试用例设计文档（216个测试用例）** | design | **active** |
| [multi_dimension_isolation_design_20260331.md](design/multi_dimension_isolation_design_20260331.md) | 多维度隔离设计方案（已整合至最终方案） | design | archived |
| `design/container_isolation_analysis_20260330.md` | 用户隔离容器化方案技术分析 | design | archived-reference（当前 checkout 未收录） |
| [consumer_guidance_design_20260330.md](design/consumer_guidance_design_20260330.md) | Consumer 专属引导内容设计方案 | design | superseded-partial |
| `design/session_workspace_revised_design_20260330.md` | Gateway Session Workspace 修正设计方案 | design | archived-reference（当前 checkout 未收录） |
| `design/deep_isolation_final_design_20260330.md` | 多租户深度隔离最终设计方案 | design | archived-reference（当前 checkout 未收录） |
| [parent_media_workorder_contract_20261007.md](design/parent_media_workorder_contract_20261007.md) | **测试渲染管线 v4 媒体工单契约（AIService 异步适配器 + Agent接单）** | design | **active** |

## plans/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [bot_solution_dev_plan_20260324.md](plans/bot_solution_dev_plan_20260324.md) | **Bot 统一方案开发计划（58 原子任务）** | plan | **active** |
| [multimodal_reception_plan.md](plans/multimodal_reception_plan.md) | 多模态消息接收功能实施计划 | design | active |
| [pid_session_bind_v3.0_execution_plan_20260327.md](plans/pid_session_bind_v3.0_execution_plan_20260327.md) | **PID会话绑定v3.0方案执行计划** | plan | **active** |
| [pid_session_bind_v3.0_test_plan_20260327.md](plans/pid_session_bind_v3.0_test_plan_20260327.md) | **PID会话绑定v3.0方案测试计划** | plan | **active** |
| [tech_debt_execution_plan_20260329.md](plans/tech_debt_execution_plan_20260329.md) | **技术债务执行计划（29任务，5阶段，106.5h）** | plan | **active** |

## refactoring/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [refactoring_plan_20260316.md](refactoring/refactoring_plan_20260316.md) | Astra Gateway 重构执行方案 v1.0 | design | active |
| [rpa_issue_analysis_20260313.md](refactoring/rpa_issue_analysis_20260313.md) | Claude Code RPA 接收端问题分析与修复方案 | report | active |

## refactoring/review/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [code_review_20260313.md](refactoring/review/code_review_20260313.md) | Astra Gateway 代码审查报告 v1.0 | report | active |
| [code_review_20260315.md](refactoring/review/code_review_20260315.md) | Astra Gateway 代码审查报告 v2.0 | report | active |

## ops/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [bot_registration_guide.md](ops/bot_registration_guide.md) | 飞书机器人注册流程和用户指引 | ops | active |
| [bot_operations_manual.md](ops/bot_operations_manual.md) | 系统运维交接文档，含全流程说明 | ops | active |
| [service_management.md](ops/service_management.md) | 服务管理指南（启动/停止/排障） | ops | active |
| [antigravity_onboarding_guide_20260717.md](ops/antigravity_onboarding_guide_20260717.md) | Antigravity 接入操作指引（MCP 配置+凭证+验证步骤，面向 Antigravity AI agent） | ops | active |
| [factory_reset_recovery_guide.md](ops/factory_reset_recovery_guide.md) | macOS 恢复出厂后重建全流程（依赖→DB 恢复→Claude Code/hooks/MCP→Antigravity→验证清单） | ops | active |
| [rollout_plan_unified_capture_20260427.md](ops/rollout_plan_unified_capture_20260427.md) | **统一捕获功能灰度发布计划（10%→50%→100%灰度，完整监控和回滚方案）** | ops | **active** |

## test_reports/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [pid_session_bind_final_summary_20260327.md](test_reports/pid_session_bind_final_summary_20260327.md) | **PID会话绑定与窗口定位统一流程 - 最终总结报告** | report | active |
| [pid_session_bind_phase4_report_20260327.md](test_reports/pid_session_bind_phase4_report_20260327.md) | **PID会话绑定与窗口定位统一流程 - 阶段4测试报告** | test | active |
| [pid_session_bind_phase3_report_20260327.md](test_reports/pid_session_bind_phase3_report_20260327.md) | **PID会话绑定与窗口定位统一流程 - 阶段3测试报告** | test | active |
| [pid_session_bind_phase2_report_20260327.md](test_reports/pid_session_bind_phase2_report_20260327.md) | **PID会话绑定与窗口定位统一流程 - 阶段2测试报告** | test | active |
| [pid_session_bind_tests_20260326.md](test_reports/pid_session_bind_tests_20260326.md) | **PID会话绑定与窗口定位统一流程 - 测试报告** | test | draft |

## reports/

| 文档 | 标题 | 类型 | 状态 |
|------|------|------|------|
| [test_implementation_summary_20260427.md](reports/test_implementation_summary_20260427.md) | **测试实施总结报告 T016-T019（E2E/压力/文档/重构完成，覆盖率87%）** | report | **active** |
| [performance_test_report_20260427.md](reports/performance_test_report_20260427.md) | **并发回复捕获性能测试报告（8并发10消息/会话，吞吐量9.76任务/秒）** | report | **active** |
| [phase2_qa_verification_20260427.md](reports/phase2_qa_verification_20260427.md) | **Phase 2 核心捕获服务 QA 验证报告（26测试通过，综合评分89.75/100）** | report | **active** |
| [phase1_qa_verification_report_20260427.md](reports/phase1_qa_verification_report_20260427.md) | **Phase 1 基础设施 QA 验证报告（93测试全部通过，覆盖率91%）** | report | **active** |
| [cli_worker_design_compliance_review_20260401.md](reports/cli_worker_design_compliance_review_20260401.md) | **CLI Worker 设计符合性审查报告** | report | **active** |
| [cli_worker_integration_test_20260401.md](reports/cli_worker_integration_test_20260401.md) | **CLI Worker 集成测试报告（16测试全部通过）** | report | **active** |
| [isolation_design_review_20260331.md](reports/isolation_design_review_20260331.md) | **多维度隔离方案综合评审报告** | report | **active** |
| [multi_tenant_isolation_analysis_20260330.md](reports/multi_tenant_isolation_analysis_20260330.md) | **多租户隔离方案成本与用户体验权衡分析** | report | **active** |
| [multi_tenant_isolation_security_assessment_20260330.md](reports/multi_tenant_isolation_security_assessment_20260330.md) | **多租户隔离方案安全风险评估** | report | **active** |
| [session_project_ux_evaluation_20260330.md](reports/session_project_ux_evaluation_20260330.md) | **Gateway Session 项目管理 UX 评估报告** | report | **active** |
| [session_workspace_security_assessment_20260330.md](reports/session_workspace_security_assessment_20260330.md) | **Session 工作区安全风险评估** | report | **active** |
| [hooks_enforcement_analysis_20260330.md](reports/hooks_enforcement_analysis_20260330.md) | **Hooks 执行机制分析报告** | report | **active** |
| [architecture_audit_20260329.md](reports/architecture_audit_20260329.md) | **Astra Gateway 架构审计与技术债务分析** | report | **active** |
| [architecture_review_20260325.md](reports/architecture_review_20260325.md) | **Astra Gateway 架构审查报告** | report | **active** |
| [bug_report_20260329.md](reports/bug_report_20260329.md) | **代码错误排查报告 v2.0** | report | **active** |
| [bug_report_20260324.md](reports/bug_report_20260324.md) | **代码错误排查报告 v1.0** | report | **active** |

---

## 脚本组织

### scripts/ 根目录脚本

服务启动和管理脚本

| 脚本 | 用途 |
|------|------|
| `start_cli_worker.sh` | CLI Worker 启动脚本（用于 claude -p 集成） |
| `switch_consumer_mode.sh` | RPA ↔ CLI 模式切换脚本 |
| `start_all.sh` | 统一服务管理入口（start/stop/restart/status/health） |
| `health_check.sh` | 服务健康检查脚本 |
| `health_check_full.sh` | 完整健康检查脚本（含详细诊断） |
| `ws_doctor.sh` | WebSocket 诊断工具 |
| `rpa_manager.sh` | RPA 进程管理脚本 |
| `start_websocket_receiver.py` | WebSocket 接收器启动脚本 |

### scripts/db_utils/

数据库工具脚本，用于数据库检查、清理和维护

| 脚本 | 用途 |
|------|------|
| `check_gateway_sessions.py` | 检查 Gateway Sessions 数据库记录 |
| `check_postgres.py` | 检查 PostgreSQL 数据库连接和状态 |
| `clear_gateway_sessions.py` | 清空 Gateway Sessions 数据库（支持 --force 参数） |

### scripts/dev_utils/

开发工具脚本，用于开发辅助和版本发布

| 脚本 | 用途 |
|------|------|
| `fetch_feishu_doc.py` | 从飞书获取并更新文档 |
| `release_v3.sh` | v3.0 版本发布脚本 |

### scripts/mcp/

MCP 相关脚本

| 脚本 | 用途 |
|------|------|
| `start_mcp.sh` | 启动 MCP 服务器 |
| `start_mcp_debug.sh` | 启动 MCP 服务器（调试模式） |

---

*最后更新: 2026-10-14*
