---
trigger: always_on
description: Astra Gateway 项目的 AI 开发规范，所有 AI 工具在此项目中必须遵守。
---

# Astra Gateway AI 开发规范

## 代码质量红线

以下行为在任何情况下都**不可接受**，如果违反则该任务视为未完成：

1. 使用 `pass` 作为函数体（空实现）
2. 使用 `# TODO` / `# FIXME` 代替真实实现
3. 返回 mock 数据或硬编码值代替真实查询
4. 省略异常处理
5. 跳过验收命令直接报告"已完成"

## 开发流程要求

- **一次只做一个原子任务**，不要批量实现
- **先读再写**：修改文件前必须先完整阅读该文件
- **验收命令必须执行**：每个任务都有验收命令，必须运行并通过
- **失败必须修复**：验收命令失败时必须就地修复，不得跳过

## 项目约定

- 日志格式：`logger = logging.getLogger(__name__)`
- 数据库操作：使用 SQLAlchemy ORM，通过 `get_db_session()` 获取 session
- 加密：密钥相关使用 `src/utils/crypto.py` 中的工具
- 配置：优先从 DB 读取，JSON 仅作 fallback
- 渠道抽象：所有路由相关模型必须包含 `channel_code` 字段

## 通信交互规范（第三代 Daemon 模式 / 免调 MCP 铁律）

- **免调 MCP 发送回复（Claude 模式）**：
  系统已全面升级为第三代 Daemon 旁路监听架构。Agent **严禁在日常沟通、排障汇报、任务反馈中主动调用 MCP `send_message` 发送卡片**！
  Agent 只需在当前终端/对话窗口中自然回复，后台守护进程会自动监听最终回复流并精准推送到飞书对应 Thread，杜绝重复发卡。
- **文档在线化（仅限显式要求）**：当用户明确要求“写文档/发文档”时，生成本地 Markdown 后，方可调用 MCP `publish_doc` 发布为飞书云文档。

## 关键文件索引

历史 `docs/design/bot_solution_v3_20260324.md` 未收录于当前 checkout，仅作归档参考，不要求强制读取；实施前按当前任务定位现有设计和源码。

| 文件 | 角色 |
|------|------|
| `docs/design/agent_centric_coding_standards_20261008.md` | 机器原生代码工程规范（适用条款需遵守；1.3-draft，工具链验证待完成） |
| `docs/design/astra_gateway_multi_tenant_isolation_solution_20260331.md` | 多租户隔离设计；具体模块同时核对当前源码与契约 |
| `docs/plans/bot_solution_dev_plan_20260324.md` | 开发计划（任务追踪） |
| `.agents/workflows/implement.md` | 开发流程 |
| `.agents/workflows/review.md` | 审查流程 |
