# Astra Gateway

先读取本仓 `AGENTS.md`，再按当前任务使用 `.agents/rules/dev-standards.md`；外部消息/文档发布须有用户明确的目的地授权。历史或未安装的全局规则仅作背景，不能强制依赖已退役中央 DevOps。

AI 开发工具路由平台。统一管理多渠道输入（飞书/钉钉/IM）和多消费者处理（Claude Code/Antigravity/Cursor）。

## 技术栈

- Python 3.9+ / FastAPI / SQLAlchemy 2.0 / PostgreSQL
- 代码风格: black (line-length 88) + isort (profile "black")；现有 CI 运行 `mypy src/`，`pyproject.toml` 标记存量类型债、尚未恢复 strict，不能声称严格门禁已生效。
- 测试: pytest (markers: unit/integration/e2e/asyncio)

## 架构：3 个独立进程

1. **Gateway API** (port 8000) — HTTP API + MCP Server
2. **WebSocket Receiver** — 飞书消息接收，写入 PostgreSQL
3. **Claude Code RPA** — 从 DB 拉取消息注入终端

### 回复推送机制

AI 回复不经过独立捕获服务，由 Claude Code hook（`~/.claude/hooks/transcript_watcher.py`，
经 PostToolUse hook `start_watcher_hook.sh` 拉起）实时监听会话 JSONL 并推送飞书卡片。

> 遗留 ReplyCaptureService / capture_task 链路已于 2026-08 退役删除；
> `capture_tasks` 表保留，待后续专门迁移 drop。

## 目录结构规则

```
src/
  models/       # SQLAlchemy ORM 模型（纯数据定义，无业务逻辑）
  core/         # 基础设施（database, auth, crypto, security, channels, message_router）
  config/       # 配置加载（env → JSON → DB fallback）
  services/     # 业务逻辑层（dispatcher, sender, receiver, session_store）
    channels/   # 渠道适配器（base/ 抽象接口 + feishu/ 实现）
  processors/   # RPA 桥接器（base_rpa + claude_code/ + antigravity/）
  api/v1/       # REST API 路由（FastAPI routers, prefix /api/v1/）
  mcp/          # MCP Server（tools 包装 service 层）
  watchdog/     # 自治任务注入编排器
  utils/        # 工具模块
```

### 分层依赖规则（严格遵守）

```
models ← core ← config ← services ← api/mcp/processors
```

- **禁止反向依赖**：core 不得 import services，models 不得 import core/services
- services 层通过接口/依赖注入与 core 交互
- processors 通过 service 层访问数据，不直接操作 database

### 文件放置规则

| 类型 | 位置 | 命名 |
|------|------|------|
| ORM 模型 | `src/models/` | `snake_case.py`，新模型须在 `__init__.py` 注册 |
| API 路由 | `src/api/v1/` | `{resource}_routes.py` |
| 业务服务 | `src/services/` | `{domain}_service.py` |
| 渠道适配器 | `src/services/channels/{channel}/` | 继承 `base/channel_adapter.py` |
| 消费者适配器 | `src/services/consumers/` | 继承 `base_adapter.py`（ConsumerAdapter） |
| RPA 处理器 | `src/processors/{consumer}/` | 继承 `base_rpa.py` |
| MCP 工具 | `src/mcp/tools/` | `{domain}_tools.py` |
| 数据库迁移 | `alembic/versions/` | Alembic 管理 |
| 配置文件 | `configs/` | JSON/YAML |
| 运维脚本 | `scripts/` | Shell/Python |
| 文档 | `docs/{category}/` | 带 YAML frontmatter，在 `docs/INDEX.md` 注册 |
| 报告 | `docs/reports/` | `{topic}_{YYYYMMDD}.md` |
| 测试 | `tests/` | `test_{module}.py` |

### 禁止放置

- 根目录不放散落的 .md（CLAUDE.md / CHANGELOG.md / README.md 除外）
- `src/` 下不放运行时数据（PID 文件、state.json 等放 `data/`）
- `dist/` 构建产物不提交 git

## 代码规范（本项目补充）

> 通用编码风格、安全、测试、文档规则见全局 rules，此处仅列本项目特有约定。

- 数据类使用 `@dataclass(frozen=True)`（SQLAlchemy 模型除外）
- 新增 ORM 模型须在 `src/models/__init__.py` 注册导出
- 渠道/消费者适配器须继承对应 base 类，不得在平台层硬编码特定实现

## 数据库

- PostgreSQL `astra_gateway`，连接池 size=10, overflow=20
- Base 定义在 `src/core/database.py`
- 11 个模型: Consumer, ReceivedMessage, SentMessage, Notification, AuditLog, ChatMember, GatewaySession, Bot, BotChat, WatchdogTask, MCPIdempotency
- 迁移: Alembic (`alembic/versions/`), 旧迁移归档于 `database/migrations_legacy/`

## 配置管理

- 环境变量: `.env`（不提交 git），`.env.example` 为模板
- Bot 配置: `configs/bot_config.json`（从 `configs/bot_config.example.json` 复制并填写）
- 会话别名: `data/conversation_aliases.json`（可选，从 `data/conversation_aliases.example.json` 复制）
- 渠道凭证: 环境变量 `FEISHU_APP_ID_{SUFFIX}` / `FEISHU_APP_SECRET_{SUFFIX}`

## 常用命令

```bash
# 服务管理（统一入口）
scripts/start_all.sh {start|stop|restart|status|health|kill-all|logs}

# WebSocket 诊断
scripts/ws_doctor.sh {diagnose|restart|tail}

# 数据库
scripts/db_utils/check_gateway_sessions.py
scripts/db_utils/clear_gateway_sessions.py --force

# 测试
pytest -v --tb=short
pytest -m unit
pytest -m integration

# MCP
scripts/mcp/start_mcp.sh
```

## 平台架构模式

所有功能设计遵循三层平台模式：

```
输入端 Channel Adapter（飞书/钉钉/IM）
    ↓
平台层 Astra Core（Session 管理/工作区/消息路由/权限）
    ↓
处理端 Consumer Adapter（Claude Code/Antigravity/Cursor）
```

- 平台层不含任何消费者/渠道特定逻辑
- 新增渠道 = 新增 ChannelAdapter 实现
- 新增消费者 = 新增 ConsumerAdapter 实现
- 当前设计入口见 `docs/INDEX.md`；历史 `docs/design/platform_session_design_20260329.md` 未收录于当前 checkout，仅保留归档引用，平台行为以现存设计与源码为准。

## 文档规则

> 若已安装全局 `documentation.md` 可作为格式参考；未安装时使用本仓文档的 YAML 元数据与 `docs/INDEX.md` 登记约定，不要求读取不存在的文件。

- 新文档必须在 `docs/INDEX.md` 注册
- 设计文档目录: `docs/design/`，报告: `docs/reports/`
- 技术债务跟踪: `docs/reports/architecture_audit_20260329.md`
