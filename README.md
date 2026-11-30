# Astra Gateway

企业级 AI-Agentic 命令中心

## 项目简介

Astra Gateway 是一个基于 FastAPI + PostgreSQL + MCP 的多渠道消息网关，支持飞书消息的收发、转换和路由。

## 核心特性

- **多渠道支持**：飞书消息收发、文档转换
- **MCP 协议**：完整的 Model Context Protocol 实现
- **多消费者模式**：支持多个 AI Agent 同时消费消息
- **RPA 集成**：通过 AppleScript 注入到各种 IDE
- **统一 Sender 服务**：命名路由的消息发送
- **消费者管理**：独立的消费者服务架构，动态配置

## 快速开始

### 环境要求

- Python 3.9+
- PostgreSQL 12+
- 飞书开放平台账号

### 安装

```bash
# 克隆项目
cd /path/to/astra-gateway

# 安装依赖
pip install -r requirements.txt

# 配置环境变量与机器人配置
cp .env.example .env
cp configs/bot_config.example.json configs/bot_config.json
# 编辑 .env 文件，填入飞书应用凭证；编辑 configs/bot_config.json 配置机器人与会话 ID
```

### 启动服务

```bash
# 启动主服务
python3 -m uvicorn src.main:app --host 0.0.0.0 --port 8000

# 启动 WebSocket 接收服务
python3 scripts/start_websocket_receiver.py

# 启动消费者服务（使用 RPA Manager）
python3 scripts/rpa_manager.py start claude_code
python3 scripts/rpa_manager.py start antigravity_ide
```

## 目录结构

```
astra_gateway/
├── src/
│   ├── api/              # API 接口
│   ├── core/             # 核心模块（数据库、注册表、安全）
│   ├── models/           # 数据模型
│   ├── processors/       # RPA 处理器（统一消费者架构）
│   │   ├── base_rpa.py            # RPA 基类
│   │   ├── claude_code_rpa/       # Claude Code 消费者
│   │   │   ├── __main__.py        # 入口文件
│   │   │   ├── claude_locator.py  # IDE 窗口定位
│   │   │   ├── injector.py        # AppleScript 注入器
│   │   │   └── session_capture.py # 会话捕获
│   │   └── antigravity_ide_rpa/   # Antigravity IDE 消费者
│   │       ├── __main__.py        # 入口文件
│   │       └── locator.py         # IDE 窗口定位
│   ├── services/         # 业务服务
│   │   ├── channels/     # 渠道适配器（飞书）
│   │   └── sender_service.py
│   └── mcp/              # MCP Server
│
├── scripts/              # 脚本
│   └── rpa_manager.py    # RPA 总控服务
│
├── docs/                 # 文档
├── configs/              # 配置文件
└── data/                 # 数据文件
```

## RPA Manager 总控服务

Astra Gateway 提供统一的 RPA 管理服务，支持消费者服务的启动、停止、监控和配置。

### 命令行接口

```bash
# 查看所有服务状态
python3 scripts/rpa_manager.py status

# 启动指定消费者
python3 scripts/rpa_manager.py start claude_code

# 停止指定消费者
python3 scripts/rpa_manager.py stop claude_code

# 重启指定消费者
python3 scripts/rpa_manager.py restart claude_code

# 启动/停止所有服务
python3 scripts/rpa_manager.py start --all
python3 scripts/rpa_manager.py stop --all

# 查看机器人配置
python3 scripts/rpa_manager.py bots

# 查看消费者-机器人映射
python3 scripts/rpa_manager.py mappings

# 管理映射关系
python3 scripts/rpa_manager.py assign claude_code astra
python3 scripts/rpa_manager.py unassign claude_code astra

# 交互式菜单
python3 scripts/rpa_manager.py
```

### 消费者服务架构

每个消费者服务独立运行在自己的进程中，通过 RPA Manager 统一管理：

```
src/processors/
├── base_rpa.py            # RPA 基类（消息轮询、注入逻辑）
├── claude_code_rpa/       # Claude Code 消费者
│   ├── __main__.py        # 入口：继承 BaseRpa，实现特定注入
│   ├── claude_locator.py  # Claude Code 窗口定位（AppleScript）
│   ├── injector.py        # AppleScript 注入逻辑
│   └── session_capture.py # 会话捕获和消息合并
└── antigravity_ide_rpa/   # Antigravity IDE 消费者
    ├── __main__.py        # 入口：继承 BaseRpa，实现特定注入
    └── locator.py         # Antigravity IDE 窗口定位
```

**架构改进（2025-03-25）**：
- 从 `consumers/` 迁移到 `src/processors/`，统一代码组织
- 消费者服务作为 Python 模块，支持 `python -m src.processors.claude_code_rpa` 启动
- 共享 `base_rpa.py` 核心逻辑，减少重复代码
- 支持通过 RPA Manager 动态启动/停止

### 动态机器人配置

消费者服务的机器人配置从数据库动态读取，支持灵活的映射关系：

```sql
-- 查看映射关系
SELECT * FROM consumer_bot_mappings;

-- 添加映射
INSERT INTO consumer_bot_mappings (consumer_name, bot_id) VALUES
('claude_code', 'astra'),
('antigravity_ide', 'ops');
```

## 使用示例

### 发送消息

```python
from src.services.sender_service import get_sender_service, SendMessage, MessageType

sender = get_sender_service()
sender.initialize_from_config()

msg = SendMessage(
    message_type=MessageType.TEXT,
    content="Hello from Astra Gateway!"
)

result = sender.send('astra', msg)
```

### 发布文档

```python
doc_url = sender.send_markdown_doc(
    bot_id='astra',
    md_file_path='docs/USER_GUIDE.md',
    title='用户使用手册'
)
```

## 数据模型

Astra Gateway 采用分表架构，将接收消息和发送消息分离存储：

- **received_messages**: 存储从飞书接收的用户消息，供 RPA 处理
- **sent_messages**: 存储通过 MCP/CLI 发送的消息，记录用途，不供 RPA 处理
- **consumer_bot_mappings**: 消费者-机器人映射关系

当前数据库模型与迁移以 `src/models/` 和 `alembic/versions/` 为准；[文档索引](docs/INDEX.md) 提供现存说明，旧 `docs/DATABASE_SCHEMA.md` 仅作归档引用。

## 核心设计

### 消息流向

```
飞书接收 → received_messages → RPA 消费者 → IDE 注入
                                ↓
Claude Code 处理 → MCP 发送 → sent_messages → 飞书
```

### RPA 隔离机制

- RPA 只查询 `received_messages` 表
- 通过 `bot_id` 实现权限隔离
- 发送的消息写入 `sent_messages` 表，避免循环注入
- 消费者服务独立运行，互不干扰

## 文档

- [当前文档索引](docs/INDEX.md)
- [Agent 执行入口](AGENTS.md)
- [多租户隔离方案](docs/design/astra_gateway_multi_tenant_isolation_solution_20260331.md)
- [媒体工单契约](docs/design/parent_media_workorder_contract_20261007.md)
- [部署指南](docs/ops/agent_deployment_guide.md)
- [机器人运维手册](docs/ops/bot_operations_manual.md)

### 历史文档引用（归档参考）

旧 README 曾引用 `docs/DATABASE_SCHEMA.md`、`docs/TECHNICAL_SPEC_V3.0.md`、`docs/USER_GUIDE.md`、`docs/MCP_TOOLS_GUIDE.md`、`docs/API_REFERENCE.md`、`docs/DEPLOYMENT_GUIDE.md`。这些文件未收录于当前 checkout，保留名称用于历史查找，不作为当前必读入口或执行依据。

## 许可证

MIT License
