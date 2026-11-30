---
title: 飞书机器人运维交接文档
source: docs/ops/bot_operations_manual.md
type: ops
status: active
version: "1.1"
created: 2026-03-23
updated: 2026-03-23
owner: astra
project: astra_gateway
---

# 飞书机器人运维交接文档

## 目录

1. [系统架构概览](#1-系统架构概览)
2. [消息接收全流程](#2-消息接收全流程)
3. [消息发送全流程](#3-消息发送全流程)
4. [进程管理](#4-进程管理)
5. [数据库管理](#5-数据库管理)
6. [配置文件说明](#6-配置文件说明)
7. [故障排查指南](#7-故障排查指南)
8. [机器人清单](#8-机器人清单)

---

## 1. 系统架构概览

### 1.1 整体架构

```
飞书群聊
  │
  ▼
┌─────────────────────────────────────┐
│  WebSocket 接收器                    │
│  scripts/start_websocket_receiver.py │
│  src/channels/feishu/websocket_client.py │
│                                      │
│  功能：维护与飞书的 WebSocket 长连接  │
│  每个 bot 一个独立连接               │
└──────────────┬──────────────────────┘
               │ 写入
               ▼
┌─────────────────────────────────────┐
│  PostgreSQL                          │
│  表：received_messages               │
│                                      │
│  字段：bot_id, message_id, content,  │
│        sender_id, chat_id, status    │
│  新消息 status = 'pending'           │
└──────────────┬──────────────────────┘
               │ 轮询
               ▼
┌─────────────────────────────────────┐
│  RPA 桥接器                          │
│  src/processors/claude_code_rpa/     │
│                                      │
│  功能：轮询 pending 消息，注入终端    │
│  consumer_id: claude_code            │
│  poll_interval: 5秒                  │
└──────────────┬──────────────────────┘
               │ 注入
               ▼
┌─────────────────────────────────────┐
│  Claude Code 终端                    │
│                                      │
│  处理消息 → 调用 MCP 工具回复       │
└──────────────┬──────────────────────┘
               │ MCP 工具调用
               ▼
┌─────────────────────────────────────┐
│  消息发送服务                        │
│  src/services/sender_service.py      │
│  src/channels/feishu/sender.py       │
│                                      │
│  功能：通过飞书 API 发送消息         │
└──────────────┬──────────────────────┘
               │ HTTP API
               ▼
          飞书群聊（回复）
```

### 1.2 关键路径

| 方向 | 路径 | 延迟 |
|------|------|------|
| 接收 | 飞书 → WebSocket → DB → RPA → 终端 | ~5-10秒 |
| 发送 | 终端 → MCP → SenderService → 飞书 API → 飞书 | ~1-2秒 |

### 1.3 项目目录结构（运维相关）

```
astra_gateway/
├── configs/
│   └── bot_config.json          # WebSocket 接收器的 bot 配置
├── config/
│   └── .env                     # 主环境变量（DATABASE_URL 等）
├── .env                         # 飞书凭证环境变量
├── scripts/
│   ├── start_websocket_receiver.py  # WebSocket 接收器入口
│   └── register_astra_bot.py        # Bot 注册脚本
├── src/
│   ├── channels/feishu/
│   │   ├── websocket_client.py      # WebSocket 客户端（与飞书建连）
│   │   └── sender.py                # 飞书消息发送器
│   ├── processors/
│   │   ├── base_rpa.py              # RPA 基类（轮询逻辑）
│   │   └── claude_code_rpa/         # Claude Code RPA 桥接器
│   │       └── __main__.py
│   ├── services/
│   │   ├── sender_service.py        # 发送服务（管理多 bot sender）
│   │   └── bot_service.py           # Bot 业务服务
│   └── models/
│       └── bot.py                   # Bot ORM 模型
├── logs/
│   ├── websocket_receiver.log       # WebSocket 接收器日志
│   └── claude_code_rpa.log          # RPA 桥接器日志
└── database/
    └── migrations/                  # Alembic 数据库迁移
```

---

## 2. 消息接收全流程

### 2.1 流程概述

用户在飞书群聊发送消息 → 系统自动接收并注入 Claude Code 终端。

### 2.2 步骤详解

#### 步骤 1：WebSocket 接收器启动

**入口文件**：`scripts/start_websocket_receiver.py`

启动流程：
1. 读取 `configs/bot_config.json`，获取所有 bot 配置
2. 对每个 bot，用 `env_suffix` 拼接环境变量名：
   - `FEISHU_APP_ID_{SUFFIX}` → 获取 app_id
   - `FEISHU_APP_SECRET_{SUFFIX}` → 获取 app_secret
3. 构建 `_bot_credentials` 全局字典
4. 创建 `FeishuWebSocketClient` 实例
5. 启动 WebSocket 长连接（每个 bot 独立连接）

**关键代码路径**：
```
start_websocket_receiver.py: main()
  → 读取 configs/bot_config.json
  → 遍历 bots，os.getenv() 获取凭证
  → FeishuWebSocketClient.__init__()
    → websocket_client.py: _load_bot_configs()
  → 启动 asyncio 事件循环
```

**凭证解析规则**：
| bot_id | env_suffix | 环境变量名 |
|--------|-----------|-----------|
| astra | （空） | `FEISHU_APP_ID` / `FEISHU_APP_SECRET` |
| ops | OPS | `FEISHU_APP_ID_OPS` / `FEISHU_APP_SECRET_OPS` |
| my_bot | MYBOT | `FEISHU_APP_ID_MYBOT` / `FEISHU_APP_SECRET_MYBOT` |
| feed_bot_a | NEWSRADAR | `FEISHU_APP_ID_NEWSRADAR` / `FEISHU_APP_SECRET_NEWSRADAR` |

#### 步骤 2：飞书 WebSocket 连接建立

**文件**：`src/channels/feishu/websocket_client.py`

1. 使用 app_id + app_secret 获取飞书 tenant_access_token
2. 用 token 请求飞书 WebSocket 端点，获得连接 URL
3. 建立 WebSocket 长连接
4. 接收到消息时触发 `on_message` 回调

#### 步骤 3：消息解析与存储

**文件**：`src/channels/feishu/websocket_client.py` → `FeishuMessageProcessor`

收到飞书推送后：
1. 解析消息 JSON，提取：
   - `message_id` — 消息唯一 ID
   - `chat_id` — 群聊 ID
   - `sender_id` — 发送者 ID
   - `content` — 消息文本内容
   - `msg_type` — 消息类型（text/image/...）
2. 去重检查（避免重复处理同一消息）
3. 写入 PostgreSQL `received_messages` 表：
   - `status = 'pending'` — 等待 RPA 拉取
   - `bot_id` — 接收此消息的 bot
   - `channel_code = 1` — 飞书渠道

**数据库表**：`received_messages`

| 字段 | 类型 | 说明 |
|------|------|------|
| id | SERIAL | 自增主键 |
| message_id | VARCHAR | 飞书消息 ID（去重用） |
| bot_id | VARCHAR(64) | 接收 bot |
| chat_id | VARCHAR(128) | 群聊 ID |
| sender_id | VARCHAR(128) | 发送者 ID |
| content | TEXT | 消息内容 |
| msg_type | VARCHAR(32) | 消息类型 |
| channel_code | INTEGER | 渠道代码（1=飞书） |
| status | VARCHAR(16) | pending/processed/failed |
| created_at | TIMESTAMP | 创建时间 |
| processed_at | TIMESTAMP | 处理时间 |

#### 步骤 4：RPA 轮询消息

**文件**：`src/processors/base_rpa.py`

RPA 基类的轮询机制：
1. 每 5 秒查询一次 `received_messages` 表
2. 过滤条件：
   - `status == 'pending'`
   - `bot_id IN (有效 bot 列表)`
3. 有效 bot 列表获取（`_get_effective_bot_ids()` 方法）：
   - 优先使用 `self.bot_names`（如果构造时传入）
   - 否则调用 `BotService.get_consumer_bot_ids(consumer_id)`
     - 先通过 `_resolve_consumer_id()` 将 consumer name (`claude_code`) 解析为 consumer_id (`claude_4128b6e6`)
     - 然后查询 `consumer_bot_bindings` 表获取绑定的 bot_id 列表

**关键**：如果 `consumer_bot_bindings` 中没有某个 bot 的绑定记录，RPA 就无法拉取该 bot 的消息！

#### 步骤 5：消息注入终端

**文件**：`src/processors/claude_code_rpa/__main__.py`

`ClaudeRPABridge` 类：
1. 继承 `BaseRPA`，`consumer_id = "claude_code"`
2. 收到 pending 消息后：
   - 格式化消息内容
   - 通过 `osascript`（macOS AppleScript）将文本注入当前活跃的 Claude Code 终端
   - 更新消息状态为 `processed`
3. 错误处理：注入失败则标记为 `failed`

### 2.3 接收流程时序图

```
用户(飞书)     WebSocket接收器     PostgreSQL     RPA桥接器     Claude终端
    │               │                │              │              │
    │──发送消息──→  │                │              │              │
    │               │──解析+去重──→  │              │              │
    │               │   写入DB   ──→ │              │              │
    │               │               (pending)       │              │
    │               │                │              │              │
    │               │                │  ←──轮询──── │              │
    │               │                │──返回消息──→ │              │
    │               │                │              │──注入终端──→ │
    │               │                │  ←──更新状态─ │              │
    │               │               (processed)     │              │
```

---

## 3. 消息发送全流程

### 3.1 流程概述

Claude Code 处理完消息后，通过 MCP 工具调用发送回复到飞书群聊。

### 3.2 步骤详解

#### 步骤 1：MCP 工具调用

**工具**：`mcp__astra-gateway__send_message`

Claude Code 调用 MCP 工具时提供：
- `api_key` — Consumer API Key（身份认证）
- `api_secret` — Consumer API Secret（签名验证）
- `bot_id` — 使用哪个 bot 发送（如 `astra`）
- `message_type` — 消息类型（`text`/`card`/`image`/`file` 等）
- `content` — 消息内容
- `chat_id` — （可选）目标群聊，不填则使用 bot 默认群聊

#### 步骤 2：Gateway API 路由

**文件**：`src/api/messages.py`

MCP 工具调用实际是 HTTP 请求到 Gateway API：
1. 验证 `api_key` + `api_secret` 的合法性
2. 检查 consumer 是否有权限使用该 bot（查 `consumer_bot_bindings`）
3. 路由到 `SenderService`

#### 步骤 3：SenderService 分发

**文件**：`src/services/sender_service.py`

`SenderService` 管理多个 bot 的发送器：
1. `get_sender(bot_id)` — 获取对应 bot 的发送器实例
   - 优先从内存缓存获取（启动时从 `bot_config.json` 批量加载）
   - 缓存未命中则从 DB `bots` 表加载（懒加载兜底）
2. 发送器实例持有 bot 的 `app_id` 和 `app_secret`
3. 调用发送器的 `send()` 方法

**初始化流程**：
```
SenderService.initialize_from_config()
  → 读取 configs/bot_config.json
  → 遍历每个 bot
  → 创建 FeishuSender 实例
  → 缓存到 self._senders 字典
```

#### 步骤 4：FeishuSender 发送

**文件**：`src/channels/feishu/sender.py`

1. 使用 `app_id` + `app_secret` 获取（或刷新）`tenant_access_token`
2. 根据 `message_type` 构造飞书 API 请求体：
   - `text` → `{"text": "内容"}`
   - `card` → 交互式卡片 JSON
   - `image` → 先上传图片获取 `image_key`，再发送
   - `file` → 先上传文件获取 `file_key`，再发送
3. 调用飞书 API `POST /im/v1/messages`
4. 处理响应，记录发送结果

**飞书 API 端点**：
| 操作 | 端点 |
|------|------|
| 获取 token | `POST /auth/v3/tenant_access_token/internal` |
| 发送消息 | `POST /im/v1/messages` |
| 上传图片 | `POST /im/v1/images` |
| 上传文件 | `POST /im/v1/files` |
| 回复消息 | `POST /im/v1/messages/{message_id}/reply` |

#### 步骤 5：发送结果处理

1. 成功：返回飞书 `message_id`，更新 `bots` 表的 `total_messages_sent` 计数
2. 失败：记录错误日志，更新 `total_errors` 计数，返回错误信息给 Claude Code

### 3.3 发送流程时序图

```
Claude终端     MCP/Gateway API     SenderService     FeishuSender     飞书API
    │               │                  │                │              │
    │──MCP调用──→   │                  │                │              │
    │               │──验证权限──→     │                │              │
    │               │   路由       ──→ │                │              │
    │               │                  │──get_sender──→ │              │
    │               │                  │                │──获取token──→│
    │               │                  │                │←──token─────│
    │               │                  │                │──发送消息──→│
    │               │                  │                │←──结果──────│
    │               │←──────────────── │←────────────── │              │
    │←──返回结果──  │                  │                │              │
```

### 3.4 其他 MCP 工具

| 工具 | 功能 | 文件 |
|------|------|------|
| `send_message` | 发送消息 | `src/api/messages.py` |
| `publish_doc` | 发布 Markdown 为飞书文档 | `src/api/docs.py` |
| `register_consumer` | 注册新 Consumer | `src/api/consumers.py` |
| `get_status` | 获取 Gateway 状态 | `src/api/status.py` |
| `watchdog_*` | Watchdog 任务管理 | `src/api/watchdog.py` |

---

## 4. 进程管理

### 4.1 核心进程清单

| 进程 | 启动命令 | 功能 | 日志文件 |
|------|---------|------|---------|
| Gateway API | `python -m src.main` | HTTP API 服务 | `logs/gateway.log` |
| WebSocket 接收器 | `python -m scripts.start_websocket_receiver` | 接收飞书消息 | `logs/websocket_receiver.log` |
| RPA 桥接器 | `python -m src.processors.claude_code_rpa` | 消息注入终端 | `logs/claude_code_rpa.log` |

### 4.2 进程启动

#### 启动 Gateway API

```bash
cd /path/to/astra-gateway
# 加载环境变量
export $(grep -v '^#' .env | grep '=' | xargs)
export $(grep -v '^#' config/.env | grep '=' | xargs)

# 启动
python -m src.main &
```

#### 启动 WebSocket 接收器

```bash
cd /path/to/astra-gateway
export $(grep -v '^#' .env | grep '=' | xargs)
export $(grep -v '^#' config/.env | grep '=' | xargs)

python -m scripts.start_websocket_receiver &
```

#### 启动 RPA 桥接器

```bash
cd /path/to/astra-gateway
export $(grep -v '^#' .env | grep '=' | xargs)
export $(grep -v '^#' config/.env | grep '=' | xargs)

python -m src.processors.claude_code_rpa &
```

### 4.3 进程检查

```bash
# 查看所有 astra_gateway 相关进程
ps aux | grep -E "(start_websocket|claude_code_rpa|src.main)" | grep -v grep

# 查看特定进程
ps aux | grep start_websocket_receiver | grep -v grep
ps aux | grep claude_code_rpa | grep -v grep
```

### 4.4 进程重启

```bash
# 重启 WebSocket 接收器
kill $(ps aux | grep start_websocket_receiver | grep -v grep | awk '{print $2}')
sleep 2
cd /path/to/astra-gateway
export $(grep -v '^#' .env | grep '=' | xargs)
python -m scripts.start_websocket_receiver &

# 重启 RPA 桥接器
kill $(ps aux | grep claude_code_rpa | grep -v grep | awk '{print $2}')
sleep 2
python -m src.processors.claude_code_rpa &
```

### 4.5 进程管理注意事项

1. **修改 `bot_config.json` 后**：必须重启 WebSocket 接收器，否则新 bot 无法接收消息
2. **修改 `.env` 凭证后**：必须重启 WebSocket 接收器和 Gateway API
3. **修改 ORM 模型后**：需重启 Gateway API，WebSocket 接收器和 RPA 桥接器通常不受影响
4. **RPA 桥接器**：依赖活跃的 Claude Code 终端，如果终端关闭则注入失败（消息标记为 `failed`）
5. **进程崩溃恢复**：当前无自动重启机制，需手动重启。建议后续加入 `supervisord` 或 `pm2` 管理

---

## 5. 数据库管理

### 5.1 核心表清单

| 表名 | 用途 | 关键字段 |
|------|------|---------|
| `bots` | 机器人注册信息 | bot_id, app_id, app_secret_encrypted, status |
| `chats` | 群聊信息 | chat_id, bot_id, channel_code |
| `consumers` | 消费者（API 调用方） | consumer_id, name, api_key, api_secret |
| `consumer_bot_bindings` | 消费者与 bot 绑定关系 | consumer_id, bot_id, chat_id, status |
| `received_messages` | 接收的飞书消息 | message_id, bot_id, content, status |

### 5.2 常用查询

#### 查看所有活跃 bot

```sql
SELECT bot_id, name, app_id, status, default_chat_id, is_connected
FROM bots WHERE status = 'active'
ORDER BY bot_id;
```

#### 查看 bot 绑定关系

```sql
SELECT cb.consumer_id, c.name AS consumer_name, cb.bot_id, cb.chat_id, cb.status
FROM consumer_bot_bindings cb
JOIN consumers c ON c.consumer_id = cb.consumer_id
WHERE cb.status = 'active'
ORDER BY cb.bot_id;
```

#### 查看待处理消息

```sql
SELECT id, bot_id, chat_id, content, status, created_at
FROM received_messages
WHERE status = 'pending'
ORDER BY created_at DESC
LIMIT 20;
```

#### 查看消息处理统计

```sql
SELECT bot_id, status, COUNT(*) AS cnt
FROM received_messages
GROUP BY bot_id, status
ORDER BY bot_id, status;
```

#### 查看 Consumer 信息

```sql
SELECT consumer_id, name, type, status, rate_limit
FROM consumers
WHERE status = 'active'
ORDER BY name;
```

### 5.3 常用 Consumer 参考

| consumer_id | name | 用途 |
|-------------|------|------|
| `claude_4128b6e6` | claude_code | RPA 消息拉取 |
| `cons_fe2b1a3140794815` | system_receiver | 系统接收器 |
| `cons_1cf519257ac14ac5` | antigravity_ide | IDE 集成 |
| `cons_bddae4cf29d84c3a` | antigravity_core | 核心服务 |

### 5.4 数据库连接

```bash
# 连接方式（从环境变量获取）
# DATABASE_URL 格式：postgresql://user:password@host:port/database
export $(grep -v '^#' config/.env | grep '=' | xargs)
psql "$DATABASE_URL"

# 默认连接
psql postgresql://postgres:postgres@localhost:5432/astra_gateway
```

### 5.5 数据库维护

#### 清理已处理消息（保留 7 天）

```sql
DELETE FROM received_messages
WHERE status = 'processed'
  AND created_at < NOW() - INTERVAL '7 days';
```

#### 重置失败消息为待处理

```sql
UPDATE received_messages
SET status = 'pending', processed_at = NULL
WHERE status = 'failed'
  AND created_at > NOW() - INTERVAL '1 hour';
```

### 5.6 迁移管理

当前使用 Alembic 管理迁移，但 DB 实际 schema 已脱离迁移管理（详见 `docs/design/bot_dependency_audit_20260322.md`）。

```bash
# 查看当前迁移版本
cd /path/to/astra-gateway
alembic current

# 执行迁移
alembic upgrade head

# 回退一个版本
alembic downgrade -1
```

**注意**：由于 DB schema 曾被手动修改，新迁移需要检查幂等性（先判断列/表是否已存在再操作）。

---

## 6. 配置文件说明

### 6.1 配置文件清单

| 文件 | 路径 | 用途 | 修改后需重启 |
|------|------|------|-------------|
| bot_config.json | `configs/bot_config.json` | WebSocket 接收器 bot 配置 | WebSocket 接收器 |
| .env（根目录） | `.env` | 飞书凭证（APP_ID/SECRET） | WebSocket 接收器 + Gateway |
| .env（config） | `config/.env` | 主配置（DATABASE_URL 等） | 所有进程 |

### 6.2 bot_config.json 详解

**路径**：`configs/bot_config.json`

```json
{
  "bots": {
    "bot_id": {
      "env_suffix": "SUFFIX",
      "projects": ["项目列表"],
      "chat_id": "oc_群聊ID"
    }
  }
}
```

**字段说明**：

| 字段 | 说明 | 示例 |
|------|------|------|
| `env_suffix` | 拼接环境变量名的后缀 | `MYBOT` → `FEISHU_APP_ID_MYBOT` |
| `projects` | 关联项目列表（当前未使用） | `["default"]` |
| `chat_id` | 默认群聊 ID | `oc_xxx` |

**特殊规则**：
- `astra` bot 的 `env_suffix` 为空字符串 `""`，环境变量直接使用 `FEISHU_APP_ID`（无后缀）
- 其他 bot 的环境变量格式为 `FEISHU_APP_ID_{SUFFIX}`

### 6.3 环境变量说明

#### 根目录 `.env`（飞书凭证）

```bash
# astra bot（无后缀）
FEISHU_APP_ID=cli_xxxx
FEISHU_APP_SECRET=xxxx

# 其他 bot（带后缀）
FEISHU_APP_ID_OPS=cli_xxxx
FEISHU_APP_SECRET_OPS=xxxx

FEISHU_APP_ID_MYBOT=cli_xxxx
FEISHU_APP_SECRET_MYBOT=xxxx
```

#### config/.env（系统配置）

```bash
# 数据库
DATABASE_URL=postgresql://user:pass@host:port/dbname

# 加密密钥（Fernet 格式，已启用）
# 用于 bot app_secret 加密存储，丢失将导致无法解密
ENCRYPTION_KEY=xxxx

# 服务端口
PORT=8000
HOST=0.0.0.0
```

### 6.4 配置修改检查清单

修改配置后确认：

- [ ] 环境变量格式正确（`KEY=VALUE`，无多余空格）
- [ ] bot_config.json 是合法 JSON（可用 `python -m json.tool configs/bot_config.json` 验证）
- [ ] env_suffix 与环境变量命名一致
- [ ] 已重启受影响的进程
- [ ] 重启后日志无报错
- [ ] ENCRYPTION_KEY 已配置（`grep ENCRYPTION_KEY .env`）

---

## 7. 故障排查指南

### 7.1 消息接收不到

**症状**：用户在飞书群聊发消息，Claude Code 终端没有收到。

**排查步骤**：

| 步骤 | 检查项 | 命令/操作 | 预期结果 |
|------|--------|----------|---------|
| 1 | WebSocket 接收器是否运行 | `ps aux \| grep start_websocket \| grep -v grep` | 有进程输出 |
| 2 | WebSocket 日志是否收到消息 | `tail -50 logs/websocket_receiver.log` | 有 `收到消息` 日志 |
| 3 | 消息是否写入 DB | `SELECT * FROM received_messages ORDER BY created_at DESC LIMIT 5;` | 有 pending 记录 |
| 4 | RPA 桥接器是否运行 | `ps aux \| grep claude_code_rpa \| grep -v grep` | 有进程输出 |
| 5 | RPA 能否拉到该 bot 消息 | 查 `consumer_bot_bindings` 是否有绑定 | 有对应记录 |
| 6 | Claude 终端是否活跃 | 检查终端窗口 | 终端打开且 Claude 在运行 |

**常见原因及解决**：

| 原因 | 解决方案 |
|------|---------|
| WebSocket 接收器没运行 | 重启：`python -m scripts.start_websocket_receiver &` |
| bot 未在 `bot_config.json` 中配置 | 添加配置后重启 WebSocket 接收器 |
| `.env` 中缺少飞书凭证 | 添加 `FEISHU_APP_ID_{SUFFIX}` 和 `FEISHU_APP_SECRET_{SUFFIX}` |
| `consumer_bot_bindings` 缺少绑定 | INSERT 绑定记录（参见注册指引） |
| RPA 桥接器没运行 | 重启：`python -m src.processors.claude_code_rpa &` |
| Claude 终端关闭 | 启动新的 Claude Code 会话 |
| 消息被重复处理（去重） | 检查 `message_id` 是否已存在于 `received_messages` |

### 7.2 消息发送失败

**症状**：Claude Code 调用 MCP 工具发消息，飞书群聊没收到。

**排查步骤**：

| 步骤 | 检查项 | 命令/操作 |
|------|--------|----------|
| 1 | Gateway API 是否运行 | `ps aux \| grep "src.main" \| grep -v grep` |
| 2 | API 日志是否有错误 | `tail -50 logs/gateway.log` |
| 3 | bot 是否在 DB 中注册 | `SELECT bot_id, status FROM bots WHERE bot_id = 'xxx';` |
| 4 | Consumer 是否有权限 | `SELECT * FROM consumer_bot_bindings WHERE consumer_id = 'xxx' AND bot_id = 'xxx';` |
| 5 | 飞书 token 是否有效 | 检查日志中 token 获取是否成功 |
| 6 | 飞书 bot 是否在群聊中 | 在飞书群聊设置中确认 |

**常见原因及解决**：

| 原因 | 解决方案 |
|------|---------|
| Gateway API 没运行 | 重启：`python -m src.main &` |
| bot 未注册到 DB | 执行注册流程（参见注册指引） |
| consumer 无权限使用该 bot | 添加 `consumer_bot_bindings` 记录 |
| 飞书 token 过期 | 自动刷新，如果失败检查 `app_id`/`app_secret` 是否正确 |
| bot 不在群聊中 | 在飞书中将 bot 添加到目标群聊 |
| API Key/Secret 错误 | 核对 consumer 的凭证信息 |

### 7.3 WebSocket 断连

**症状**：WebSocket 接收器运行但不再收到消息。

**排查**：
1. 检查日志是否有断连/重连记录：`grep -i "disconnect\|reconnect\|error" logs/websocket_receiver.log | tail -20`
2. 检查网络连接是否正常
3. 检查飞书应用是否仍然有效（未被禁用/下架）
4. 重启 WebSocket 接收器

### 7.4 数据库连接失败

**症状**：进程启动报 `DATABASE_URL environment variable is required` 或连接超时。

**排查**：
1. 确认环境变量已加载：`echo $DATABASE_URL`
2. 确认 PostgreSQL 服务运行：`pg_isready`
3. 确认连接字符串正确：`psql "$DATABASE_URL" -c "SELECT 1;"`
4. 如未加载，手动加载：`export $(grep -v '^#' config/.env | grep '=' | xargs)`

### 7.5 日志位置速查

| 日志文件 | 内容 | 排查场景 |
|---------|------|---------|
| `logs/websocket_receiver.log` | WebSocket 连接、消息接收 | 接收问题 |
| `logs/claude_code_rpa.log` | 消息轮询、终端注入 | 注入问题 |
| `logs/gateway.log` | API 请求、消息发送 | 发送问题 |

---

## 8. 机器人清单

### 8.1 当前已注册 Bot

| bot_id | 名称 | env_suffix | 默认群聊 | 状态 |
|--------|------|-----------|---------|------|
| astra | Astra | （空） | oc_xxx | active |
| ops | Ops | OPS | oc_xxx | active |
| feed_bot_a | News Radar | NEWSRADAR | oc_xxx | active |
| feed_bot_b | Skills Radar | SKILLSRADAR | oc_xxx | active |
| invest | Invest | INVEST | oc_xxx | active |
| my_bot | Yeah PM | MYBOT | oc_xxx | active |

> 注：具体 chat_id 请查询 `configs/bot_config.json` 或 `bots` 表。

### 8.2 Bot 三件套检查

每个 bot 必须同时满足以下 3 个条件才能正常工作：

| # | 检查项 | 验证命令 |
|---|--------|---------|
| 1 | `bots` 表有记录 | `SELECT bot_id, status FROM bots WHERE bot_id = 'xxx';` |
| 2 | `consumer_bot_bindings` 有绑定 | `SELECT * FROM consumer_bot_bindings WHERE bot_id = 'xxx';` |
| 3 | `bot_config.json` 有配置 | `cat configs/bot_config.json \| python -m json.tool` |

**缺少任何一项的影响**：

| 缺少项 | 影响 |
|--------|------|
| 缺 `bots` 表记录 | 无法通过 API 发送消息 |
| 缺 `consumer_bot_bindings` | RPA 无法拉取该 bot 的消息 |
| 缺 `bot_config.json` 配置 | WebSocket 不会为该 bot 建连，无法接收消息 |

### 8.3 新增 Bot 检查清单

- [ ] 飞书后台创建应用并启用机器人能力
- [ ] 添加必要权限并发布应用
- [ ] 将 bot 添加到目标群聊
- [ ] `.env` 添加 `FEISHU_APP_ID_{SUFFIX}` 和 `FEISHU_APP_SECRET_{SUFFIX}`
- [ ] `configs/bot_config.json` 添加 bot 配置
- [ ] `bots` 表写入注册信息
- [ ] `consumer_bot_bindings` 表写入绑定关系
- [ ] 重启 WebSocket 接收器
- [ ] 验证消息接收（在群聊发测试消息）
- [ ] 验证消息发送（通过 MCP 工具发送测试消息）

详细步骤参见：[飞书机器人注册指引](bot_registration_guide.md)
