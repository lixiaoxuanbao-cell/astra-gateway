<div align="center">

# Astra Gateway

### 把飞书变成你的 24/7 AI Agent 指挥中心

**随时随地用手机飞书远程指挥本地 Claude Code 与 Antigravity 多项目并发干活**<br>
无需公网域名 · 第三代 Daemon 旁路守护 · 五级 Thread 智能路由 · 原生 46 工具 MCP Server

<p>
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Antigravity-Native%20LS%20RPC%20%2B%20Daemon-4285F4?style=flat-square" alt="Antigravity Native">
  <img src="https://img.shields.io/badge/FastAPI-Async%20Gateway-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL%20%2B%20Redis-Persistence-336791?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL + Redis">
  <img src="https://img.shields.io/badge/MCP-46%20Native%20Tools-6B4FBB?style=flat-square" alt="MCP 46 Tools">
  <img src="https://img.shields.io/badge/Feishu-WebSocket%20Long%20Conn-00D6B9?style=flat-square" alt="Feishu WebSocket">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-NC--Copyleft%20v1.0%20(%E9%9D%9E%E5%95%86%E7%94%A8%E5%BC%BA%E4%BC%A0%E6%9F%93)-D93F0B?style=flat-square" alt="NC-Copyleft v1.0"></a>
</p>

[Antigravity 深度集成](#-antigravity-原生深度集成旗舰特性) · [核心能力](#-核心产品能力) · [系统架构](#️-系统架构) · [5 分钟快速上手](#-5-分钟快速上手) · [MCP 工具矩阵](#-原生-46-工具-mcp-矩阵) · [文档导航](#-文档导航) · [开源协议](#-协议与商业授权)

</div>

---

> [!IMPORTANT]
> **源码开放 · 非商用强传染协议**：本项目采用 [Astra Gateway Non-Commercial Copyleft License v1.0](LICENSE) 发布，**仅限个人学习、科研与非商业个人自用**，严禁一切商业用途；任何修改、衍生作品或基于本项目提供网络交互服务的衍生系统，均须以相同协议公开完整源码。

---

## 💡 为什么选择 Astra Gateway？

写代码和跑 AI Agent 任务时，你是否经常被困在电脑前？**Astra Gateway** 将飞书彻底改造成你的**移动 AI 研发控制台**——你在通勤路上、手机上发一条飞书消息，本机多个工作区的 Claude Code 与 Antigravity 会自动接单、编码、跑测试，并把结构化卡片、飞书云文档和多维表格实时回传到原话题中。

| 痛点场景 | 传统本机 AI 编程 | **Astra Gateway 方案** |
|---|---|---|
| **离开电脑即断联** | 必须守在 IDE/终端前输入指令、看输出 | **飞书 WebSocket 长连接**：无需公网 IP / 内网穿透，手机飞书随时随地下发任务 |
| **多项目并行易串线** | 多个终端窗口来回切，消息与上下文混乱 | **多 Bot 隔离 + 五级 Thread 路由**：同一群聊不同话题自动映射独立项目与会话，互不干扰 |
| **阻塞终端 / 漏推回复** | 轮询脚本卡死终端，长任务中断后无人值守 | **第三代 Daemon 旁路架构**：后台自动唤醒目标会话，流式监听 JSONL/Transcript 实时回推卡片并支持断流自愈 |
| **长文档与结构化数据难沉淀** | 代码方案、巡检结果散落在聊天框里 | **飞书云文档只读镜像 + 17 个 Bitable 多维表格工具**：一键原地更新云文档、批量写入多维表格 |

---

## 🌌 Antigravity 原生深度集成（旗舰特性）

不同于普通"模拟键盘粘贴"的脆弱外挂，Astra Gateway 针对 **Antigravity IDE** 打造了全栈原生对接引擎——从 Language Server 动态探测、项目工作区会话创建、五级飞书话题路由，到旁路流监听与弹窗自愈，实现真正的 **24/7 无人值守多项目并发**：

### 1. Language Server 零配置动态发现（`scripts/antigravity_ls_discovery.py`）
- Antigravity IDE 每次重启都会随机变更 `language_server` 的 gRPC 监听端口与 `--csrf_token`。
- 网关内置零配置探测链路（`ps` 提取 token → `lsof` 枚举端口 → `agentapi get-conversation-metadata` 只读探活），每次投递前秒级自动锁定真实端口，**IDE 重启永不断联、告别手工填端口**。

### 2. 原生 Language Server RPC 会话与工作区管理（`src/services/antigravity_session_service.py`）
- 直连 Language Server RPC（`ListProjects` / `ReadProject` / `StartCascade` / `UpdateConversationAnnotations` / `GetAllCascadeTrajectories`）并融合本地 SQLite `conversation_summaries`，按 `projectEnvConfig` 精确创建**归属指定项目工作区**的新会话（规避裸调 `agentapi new-conversation` 无法绑定项目的问题）。
- 支持**一键接管旧会话（Takeover）**（平滑迁移别名、Bot 映射、活跃兜底与历史 Thread），并用文件锁原子写入 `conversation_aliases.json` / `bot_conversation_map.json` / `thread_conversation_map.json`。

### 3. 第三代 Daemon 精准唤醒 + 旁路流式监听（`antigravity_daemon.py` + `transcript_stream_tailer.py`）
- **原生投递不卡终端**：通过官方 `~/.gemini/antigravity/bin/agentapi send-message` 跨工作区、多会话并发精准唤醒目标会话。
- **Agent 零侵入旁路回推**：`Transcript Stream Tailer` 实时监听会话 `transcript.jsonl`（捕获 `PLANNER_RESPONSE` 与 `ERROR_MESSAGE`），Agent 只需正常输出，守护进程自动封装成飞书交互卡片推回原 Thread。
- **孤儿回复补偿 + 断流自愈**：哪怕你在本机 IDE 直接新开会话干活，**全局 Brain 孤儿回复补偿器**也能反查路由自动同步到飞书；遇到 `The stream was interrupted` 等瞬断错误自动发送自愈唤醒继续执行。

### 4. IDE 状态自愈与自动授权引擎（`src/processors/antigravity/auto_healer.py`）
- Daemon 后台定期扫描 macOS Accessibility (AX) 树，自动化解 3 大无人值守阻塞卡点：
  - **MCP 权限弹框自动放行**：识别 `Allow using this MCP tool?` 并自动确认放行；
  - **模型/网络异常自动重试**：自动点击 `Retry` / `Try again` / `Reconnect` / `Resume`；
  - **流水线确认自动推进**：自动点击 `Proceed` / `Approve` / `Confirm`，防止长任务半夜卡在确认弹窗前。

### 5. 五级飞书 Thread 智能路由 + 群内快捷指令 + 内置 Skill
每条入站消息按确定性五级优先级精确投递，同群多话题并发开发各跑各的工作区，绝不串线：

```text
P0 工单专属路由  ──▶  P1 Thread 显式绑定  ──▶  P2 DB 话题血缘  ──▶  P3 Bot 默认映射  ──▶  P4 活跃会话兜底
```

- **飞书聊天内原生控制**：在任意飞书话题发送 `/bind <别名或UUID>`、`/unbind`、`/status`，Daemon 自动拦截处理并返回回执卡片。
- **开箱即用 Agent Skill + 7 个专属 MCP 工具**：内置 [antigravity-session-routing Skill](.agents/skills/antigravity-session-routing/SKILL.md) 与 `antigravity_*` 工具集，Agent 可在对话中自主列项目、建会话、绑 Thread 与模拟路由。

### 6. 附赠：macOS 原生 Gemini.app 无损自愈守护（`scripts/gemini_daemon.py`）
- 独立后台监听 `Gemini.app` 诊断日志流，精准捕获代理重置/网络瞬断引发的 `iRPC Error 14` 与流式转圈死锁；
- 事务级清理 CoreData 坏块并通过 `googlegemini://conversation/<uuid>` DeepLink 无损拉齐云端上下文，同步向飞书推送自愈通知卡片。

```bash
# 1. 拉起第三代 Antigravity Daemon（含自动发现 + 旁路流回推 + IDE 自愈）
python3 scripts/switch_mode.py /daemon

# 2. 命令行管理 Antigravity 项目会话与飞书 Thread 路由（与 MCP 工具同源）
python3 scripts/session_manager.py list-projects --json
python3 scripts/session_manager.py create-conversation --project my-repo --alias dev --set-active --json
python3 scripts/session_manager.py bind-thread --thread-id om_xxx --target dev --bot-id ops --json
python3 scripts/session_manager.py status --json
```

---

## 🚀 核心产品能力

### 1. 零公网穿透 · 多 Bot 飞书长连接
- 基于飞书官方 WebSocket 长连接协议，**开箱即连**，无需配置公网 Webhook 域名或 Nginx 反向代理。
- 原生支持**多机器人实例隔离**（数据库优先 + `configs/bot_config.json` 兜底），每个机器人可绑定独立项目、默认会话与权限边界。
- 支持**多模态消息接收**（文本、图片、文件、音频），自动下载附件并内置 **10 秒防抖消息合并**，防止连续发多条消息打断 Agent 思考。

### 2. Claude Code 双模执行引擎（Headless CLI + macOS RPA）
- **Headless CLI 模式（推荐高并发）**：直接调用 `claude -p` 异步 Worker 执行，支持同 Chat 串行排队、跨 Chat 并行执行。
- **macOS RPA 模式**：通过 AppleScript + Accessibility API 直接定位并注入本地终端窗口，搭配 `PostToolUse` Hook（`transcript_watcher.py`）实时捕获回复。
- 一条命令 `scripts/switch_consumer_mode.sh {cli|rpa|status}` 无缝切换消费模式。

### 3. 原生 46 工具 MCP Server · 打通飞书全生态
只需在 Antigravity / Claude Code / Claude Desktop 中挂载本仓库的 stdio MCP Server，AI Agent 即刻获得完整的飞书操控与会话路由能力（见下方[完整工具矩阵](#-原生-46-工具-mcp-矩阵)）。

### 4. 企业级安全与异步工单底座
- **安全与隔离**：Fernet 对称加密存储 Bot 凭证、bcrypt 哈希存储 Consumer Secret、JWT + Admin Token 鉴权、敏感信息日志脱敏与防时序攻击校验。
- **Chat Bridge & 媒体异步工单引擎**：提供 OpenAI 兼容 `/v1/chat/completions` 与 `/sync` 桥接端点，支持 `X-Idempotency-Key` 幂等绑定、RFC 8785 规范化摘要校验与不可逆终态状态机，以及本地工单 CLI（`agent/media_worker/media_cli.py`）。

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    User["📱 飞书手机端 / 桌面端<br/>(多 Bot · 多 Thread 话题)"]
    WS["🔌 WebSocket Receiver<br/>(多模态下载 · 10s 消息合并)"]
    GW["⚡ FastAPI Gateway + DB<br/>(PostgreSQL · Redis · 幂等/鉴权)"]
    Router["🧭 第三代 Daemon & 五级路由<br/>(Antigravity Daemon / CLI Worker / RPA)"]
    Agent["🤖 本地 AI Agent<br/>(Claude Code / Antigravity)"]
    MCP["🧰 MCP Server (46 Tools)<br/>(消息 · Bitable · 云文档 · 会话路由)"]
    Tailer["📡 旁路流监听<br/>(Transcript Tailer / Hooks)"]

    User <-->|"WebSocket 长连接"| WS
    WS -->|"入库 received_messages"| GW
    GW -->|"P0~P4 路由分发"| Router
    Router -->|"agentapi / claude -p / RPA"| Agent
    Agent <-->|"stdio JSON-RPC"| MCP
    Agent -->|"会话流 JSONL"| Tailer
    MCP -->|"卡片 / 多维表格 / 云文档"| User
    Tailer -->|"自动回传飞书卡片"| User
```

---

## 🧰 原生 46 工具 MCP 矩阵

| 能力域 | 数量 | 核心工具 | 典型用途 |
|---|---:|---|---|
| **消息与文档推送** | 2 | `send_message`, `publish_doc` | 发送文本/富文本/交互卡片/图片/视频/文件；将本地 Markdown 原地镜像为永久链接不变的飞书云文档 |
| **Bot 与群聊管理** | 8 | `register_bot`, `list_bots`, `get_bot`, `update_bot`, `deactivate_bot`, `set_default_chat`, `get_chat_members`, `sync_chat_members` | 零停机动态注册/启停多飞书机器人、设置默认群、同步群成员元数据 |
| **Consumer 与路由绑定** | 5 | `register_consumer`, `bind_consumer_bot`, `unbind_consumer_bot`, `list_bindings`, `get_status` | 多租户 Consumer 注册鉴权、Bot 权限绑定、网关健康与状态查询 |
| **Watchdog 与 Relay** | 7 | `watchdog_get_status`, `watchdog_add_tasks`, `watchdog_clear_tasks`, `watchdog_list_tasks`, `relay_listen`, `relay_push_event`, `relay_ack` | 自治任务排队注入、长轮询事件消费与 ACK 确认 |
| **飞书多维表格 (Bitable)** | 17 | `bitable_create_app`, `bitable_get_app`, `bitable_list_tables`, `bitable_create_table`, `bitable_update_table`, `bitable_delete_table`, `bitable_list_fields`, `bitable_create_field`, `bitable_update_field`, `bitable_delete_field`, `bitable_list_records`, `bitable_search_records`, `bitable_create_record`, `bitable_batch_create_records`, `bitable_update_record`, `bitable_delete_record`, `bitable_push_card` | AI 直接在飞书多维表格建库建表、批量写入分析池/监控台账并推送卡片通知（写操作自动幂等防重） |
| **Antigravity 会话与路由** | 7 | `antigravity_list_projects`, `antigravity_list_conversations`, `antigravity_create_conversation`, `antigravity_bind_thread`, `antigravity_unbind_thread`, `antigravity_bind_routing`, `antigravity_get_routing_status` | 枚举本地工作区项目、新建项目绑定会话、绑定/解绑飞书 Thread、切换默认兜底或接管旧会话 |

---

## ⚡ 5 分钟快速上手

### 环境要求
- **Python**: `3.9+`（推荐 `3.11`）
- **数据库与缓存**: PostgreSQL `15+`、Redis `7+`（支持 Docker 一键拉起）
- **飞书应用**: 在[飞书开放平台](https://open.feishu.cn)创建自建应用并开启「使用长连接接收事件」（详见 [机器人注册指引](docs/ops/bot_registration_guide.md)）

### 1. 克隆并安装依赖

```bash
git clone https://github.com/lixiaoxuanbao-cell/astra-gateway.git
cd astra-gateway

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> 如需在 macOS 上使用 RPA 窗口自动化功能，可额外安装：`pip install -e ".[macos-rpa]"`。

### 2. 初始化配置与密钥

```bash
cp .env.example .env
cp configs/bot_config.example.json configs/bot_config.json
cp data/conversation_aliases.example.json data/conversation_aliases.json
```

在 `.env` 中填入：
- `JWT_SECRET_KEY`、`ADMIN_TOKEN`、`API_KEY_SECRET`、`ENCRYPTION_KEY`（可用 `.env.example` 内附带的 `secrets` / `Fernet` 单行命令生成）
- 你的飞书机器人 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`（多机器人按 `FEISHU_APP_ID_<SUFFIX>` 配置）

### 3. 启动基础依赖与数据库迁移

```bash
# 使用 Docker Compose 启动 PostgreSQL 与 Redis
docker-compose up -d postgres redis

# 执行 Alembic 数据库迁移
alembic upgrade head
```

### 4. 启动网关与守护服务

```bash
# 方式一：统一服务管理脚本
./scripts/start_all.sh start
./scripts/start_all.sh status

# 方式二：按需启动核心进程
python3 -m uvicorn src.main:app --host 0.0.0.0 --port 8000
python3 scripts/start_websocket_receiver.py

# 启动第三代 Antigravity Daemon 守护进程（按需）
python3 scripts/switch_mode.py /daemon
```

### 5. 挂载 MCP Server 到你的 AI 客户端

在项目 `.mcp.json` 或客户端 MCP 配置中指向 `scripts/mcp/start_mcp.sh`（已自动加载项目 `.env` 并锁定工作目录）：

```json
{
  "mcpServers": {
    "astra-gateway": {
      "command": "/bin/bash",
      "args": ["/path/to/astra-gateway/scripts/mcp/start_mcp.sh"]
    }
  }
}
```

---

## 📁 目录结构

```text
astra-gateway/
├── src/
│   ├── api/v1/          # FastAPI 路由 (bots, chats, consumers, messages, chat_bridge, parent_media, watchdog)
│   ├── core/            # 数据库、Fernet 加密、JWT/Token 鉴权、限流、异常检测、日志脱敏
│   ├── config/          # 渠道配置加载（DB 优先 + JSON Fallback）
│   ├── models/          # SQLAlchemy 2.0 ORM 模型（11+ 核心表）
│   ├── services/        # 业务逻辑层（Sender / Receiver / Dispatcher / Relay / Feishu Doc / Bitable / Session）
│   ├── processors/      # Claude Code (CLI/RPA) 与 Antigravity 消费者处理器
│   ├── mcp/             # 46 工具 MCP Server、client_cli 与 tools/ 拆分模块
│   └── watchdog/        # 心跳检测与自治任务注入队列
├── scripts/             # 服务总控 (start_all.sh)、Daemon (antigravity_daemon.py / gemini_daemon.py)、Hooks 与诊断脚本
├── agent/               # Agent 侧安装引导脚本与 media_worker 工单 CLI
├── alembic/             # PostgreSQL 数据库版本迁移脚本
├── configs/             # 机器人配置模板 (bot_config.example.json) 与监控配置
├── docs/                # 架构设计、运维手册与测试报告
└── tests/               # 单元测试与集成测试套件
```

---

## 📚 文档导航

| 文档 | 说明 |
|---|---|
| [USER_GUIDE.md](USER_GUIDE.md) | 用户使用手册与快速操作指南 |
| [MCP_TOOLS_GUIDE.md](MCP_TOOLS_GUIDE.md) | MCP 工具调用参数与使用示例 |
| [API_REFERENCE.md](API_REFERENCE.md) | REST API 接口规范与鉴权说明 |
| [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) | 生产与容器化部署指南 |
| [docs/ops/bot_registration_guide.md](docs/ops/bot_registration_guide.md) | 飞书机器人注册与长连接配置全流程 |
| [docs/ops/antigravity_onboarding_guide_20260717.md](docs/ops/antigravity_onboarding_guide_20260717.md) | Antigravity 接入 Astra Gateway 操作指引 |
| [.agents/skills/antigravity-session-routing/SKILL.md](.agents/skills/antigravity-session-routing/SKILL.md) | Antigravity 会话创建与五级 Thread 路由 Skill |
| [docs/ops/service_management.md](docs/ops/service_management.md) | 后台服务启停、健康检查与排障手册 |
| [docs/INDEX.md](docs/INDEX.md) | 完整设计文档、测试报告与架构文档索引 |

---

## ⚖️ 协议与商业授权

本项目采用 **[Astra Gateway Non-Commercial Copyleft License v1.0](LICENSE)**（源码开放 · 非商用强传染协议）发布：

- ❌ **禁止商业用途**：本软件及其任何衍生版本**严格禁止**用于任何商业用途，包括但不限于商业生产部署、收费 SaaS / 托管服务、商业产品集成、转售或为营利性实体提供商业利益。
- 🔁 **强传染条款（Share-Alike + 网络服务传染）**：任何对本软件的修改、Fork、二次开发、插件或组合作品，无论是源码/二进制分发，还是**通过网络（API / Bot / 云托管服务）向第三方提供交互访问**，都必须完整保留版权与协议声明，并在**完全相同的本协议（非商用 + 强传染）**下免费公开全部衍生作品的完整源代码。
- ✅ **允许范围**：个人学习、学术研究与非商业性个人自用。
- 💼 **商业授权**：如需企业级商用授权、私有化商业部署或定制集成，请通过 GitHub 联系仓库作者获取书面商业许可。
