---
title: 飞书机器人注册指引
source: docs/ops/bot_registration_guide.md
type: ops
status: active
version: "1.1"
created: 2026-03-23
updated: 2026-03-23
owner: astra
project: astra_gateway
---

# 飞书机器人注册指引

## 1. 概述

Astra Gateway 通过飞书机器人收发消息。每个机器人对应一个飞书应用，注册后即可通过 WebSocket 接收消息、通过 API 发送消息。

**注册包含 3 个必要步骤**：
1. 写入 `bots` 表（机器人基本信息）
2. 写入 `consumer_bot_bindings` 表（消费者绑定关系）
3. 配置 `configs/bot_config.json`（WebSocket 接收用）

**缺少任何一步都会导致功能异常。**

## 2. 前置条件

### 2.1 飞书后台创建应用

1. 登录 [飞书开放平台](https://open.feishu.cn)
2. 创建企业自建应用
3. 在「凭证与基础信息」页面获取：
   - **App ID**（如 `cli_yyyyyyyyyyyyyyyy`）
   - **App Secret**（如 `${FEISHU_APP_SECRET_MYBOT}`）
4. 在「机器人」页面启用机器人能力
5. 在「权限管理」中添加以下权限：
   - `im:message:receive_group_msg` — 接收群消息
   - `im:message:send_as_bot` — 以机器人身份发消息
   - `im:chat:readonly` — 读取群信息
6. 发布应用版本并审批通过
7. 将机器人添加到目标群聊，获取 **Chat ID**（如 `oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`）

### 2.2 环境变量配置

在项目根目录 `.env` 文件中添加机器人的飞书凭证：

```bash
# 格式：FEISHU_APP_ID_{SUFFIX} 和 FEISHU_APP_SECRET_{SUFFIX}
# SUFFIX 在 bot_config.json 中定义

# 示例：my_bot 的 SUFFIX 是 MYBOT
FEISHU_APP_ID_MYBOT=cli_yyyyyyyyyyyyyyyy
FEISHU_APP_SECRET_MYBOT=${FEISHU_APP_SECRET_MYBOT}

# 特殊：astra 的 SUFFIX 为空，直接用基础变量名
FEISHU_APP_ID=cli_xxxxxxxxxxxxxxxx
FEISHU_APP_SECRET=xxx
```

### 2.3 加密密钥配置

项目已启用 Fernet 加密，bot 的 `app_secret` 会加密存储到数据库。

在 `.env` 文件中确认以下配置存在：

```bash
# 加密密钥（Fernet 格式，用于 bot app_secret 加密存储）
ENCRYPTION_KEY=你的密钥
```

**生成新密钥**：

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

> **重要**：密钥丢失将导致已加密的 app_secret 无法解密。请妥善备份。

## 3. 需要提供的信息

### 3.1 必填字段

| 字段 | 类型 | 说明 | 获取方式 |
|------|------|------|----------|
| `bot_id` | String(64) | 机器人唯一标识，全局唯一 | 自定义（如 `my_bot`） |
| `name` | String(128) | 机器人显示名称 | 自定义（如 `Yeah PM`） |
| `app_id` | String(128) | 飞书应用 App ID | 飞书后台「凭证与基础信息」 |
| `app_secret` | String | 飞书应用 App Secret（加密存储） | 飞书后台「凭证与基础信息」 |
| `channel_code` | Integer | 渠道代码，飞书固定为 `1` | 固定值 |
| `channel_name` | String(32) | 渠道名称，飞书固定为 `feishu` | 固定值 |
| `chat_id` | String(128) | 默认群聊 ID | 飞书群聊链接中提取或 API 获取 |

### 3.2 可选字段

| 字段 | 默认值 | 说明 |
|------|--------|------|
| `description` | null | 机器人描述 |
| `connection_type` | `websocket` | 连接方式 |
| `capability` | `both` | 能力类型（send/receive/both） |
| `supports_text` | true | 支持文本消息 |
| `supports_card` | false | 支持卡片消息 |
| `supports_markdown` | false | 支持 Markdown |
| `supports_image` | false | 支持图片 |
| `supports_file` | false | 支持文件 |
| `supports_audio` | false | 支持音频 |
| `supports_video` | false | 支持视频 |
| `created_by` | null | 创建者标识 |

## 4. 注册完整步骤

### 步骤 1：写入 bots 表

通过 Python 脚本或 SQL 将机器人信息写入 `bots` 表：

```python
from src.core.database import get_db_session
from src.models.bot import Bot
from src.core.channels import ChannelCode

with get_db_session() as db:
    bot = Bot(
        bot_id="my_bot",
        name="Yeah PM",
        description="Yeah PM 飞书 Bot",
        channel_code=ChannelCode.FEISHU,  # 1
        channel_name="feishu",
        app_id="cli_yyyyyyyyyyyyyyyy",
        default_chat_id="oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        status="active",
        supports_text=True,
        supports_card=True,
        supports_markdown=True,
        created_by="system"
    )
    bot.set_app_secret("${FEISHU_APP_SECRET_MYBOT}")
    db.add(bot)
    db.commit()
```

### 步骤 2：写入 consumer_bot_bindings 表

**这一步极其重要，遗漏会导致 RPA 无法拉取消息！**

需要将机器人绑定到使用它的 consumer：

```sql
-- 绑定到 claude_code consumer（RPA 消息拉取用）
INSERT INTO consumer_bot_bindings
  (consumer_id, bot_id, chat_id, chat_type, is_default, status)
VALUES
  ('claude_4128b6e6', 'my_bot', 'oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', 'group', false, 'active');

-- 绑定到 system_receiver（系统接收器用）
INSERT INTO consumer_bot_bindings
  (consumer_id, bot_id, chat_id, chat_type, is_default, status)
VALUES
  ('cons_fe2b1a3140794815', 'my_bot', 'oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', 'group', false, 'active');
```

**常用 consumer_id 参考**：

| consumer_id | name | 用途 |
|-------------|------|------|
| `claude_4128b6e6` | claude_code | RPA 消息拉取 |
| `cons_fe2b1a3140794815` | system_receiver | 系统接收器 |
| `cons_1cf519257ac14ac5` | antigravity_ide | IDE 集成 |
| `cons_bddae4cf29d84c3a` | antigravity_core | 核心服务 |

### 步骤 3：配置 bot_config.json

编辑 `configs/bot_config.json`，在 `bots` 对象中添加新机器人：

```json
{
  "bots": {
    "my_bot": {
      "env_suffix": "MYBOT",
      "projects": ["default"],
      "chat_id": "oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    }
  }
}
```

字段说明：
- `env_suffix`：拼接环境变量名的后缀（`FEISHU_APP_ID_{SUFFIX}`）
- `projects`：关联的项目列表
- `chat_id`：默认群聊 ID

**注意**：修改 bot_config.json 后需要**重启 WebSocket 接收器**才能生效。

### 步骤 4：重启 WebSocket 接收器（如果修改了 bot_config.json）

```bash
# 找到进程
ps aux | grep start_websocket_receiver | grep -v grep

# 重启
kill <PID>
cd /path/to/astra-gateway
python -m scripts.start_websocket_receiver &
```

## 5. 注册后验证

### 5.1 验证 bots 表

```sql
SELECT bot_id, name, app_id, status, default_chat_id
FROM bots WHERE bot_id = 'my_bot';
```

### 5.2 验证 consumer_bot_bindings

```sql
SELECT consumer_id, bot_id, chat_id, status
FROM consumer_bot_bindings WHERE bot_id = 'my_bot';
```

### 5.3 验证 RPA 能拉取到

```python
from src.core.database import get_db_session
from src.services.bot_service import get_bot_service

with get_db_session() as db:
    svc = get_bot_service(db)
    bot_ids = svc.get_consumer_bot_ids('claude_code')
    print(f'my_bot 在列表中: {"my_bot" in bot_ids}')
```

### 5.4 端到端测试

通过飞书群聊给机器人发一条测试消息，确认：
1. WebSocket 日志出现 `[my_bot] 收到消息`
2. RPA 日志出现 `Processing message`
3. 消息被注入到 Claude 终端

## 6. 常见问题

### Q: 注册后 RPA 收不到消息？
**A**: 检查 `consumer_bot_bindings` 表是否有绑定记录。这是最常见的遗漏。

### Q: WebSocket 接收不到消息？
**A**: 检查 `bot_config.json` 是否已添加配置，以及 `.env` 中是否有对应的凭证环境变量。修改后需重启 WebSocket 接收器。

### Q: app_secret 是否安全？
**A**: 系统已配置 `ENCRYPTION_KEY`，app_secret 使用 Fernet 对称加密存储。加密密钥由 `.env` 中的 `ENCRYPTION_KEY` 环境变量提供。如果密钥未配置，系统会降级为明文存储（功能不受影响但安全性较低）。

### Q: 如何获取 Chat ID？
**A**:
1. 在飞书群聊中 @机器人 发送任意消息
2. 查看 WebSocket 接收器日志中 `chat_id` 字段
3. 或通过飞书 API `GET /im/v1/chats` 查询
