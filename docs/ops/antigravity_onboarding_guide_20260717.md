---
title: Antigravity 接入 Astra Gateway 操作指引
source: docs/ops/antigravity_onboarding_guide_20260717.md
type: ops
status: active
version: "1.0"
created: 2026-07-17
updated: 2026-07-17
owner: astra
project: astra_gateway
---

# Antigravity 接入 Astra Gateway 操作指引

> 本文档面向 **Antigravity AI agent**。按步骤操作即可完成接入并通过飞书回传消息。

## 你的身份

- **consumer 名称**：`antigravity`
- **consumer_id**：`<YOUR_CONSUMER_ID>`
- **绑定 bot**：`ops`（仅此一个，发消息时 bot_id 固定为 `ops`）
- **默认会话**：`<YOUR_CHAT_ID>`（ops 私聊）

---

## Step 1 · 配置 MCP Server

在 Antigravity 的 MCP 配置文件中加入以下 server，然后重新加载 MCP，确认 `astra-gateway` 状态为 connected：

```json
{
  "mcpServers": {
    "astra-gateway": {
      "command": "/path/to/astra-gateway/venv/bin/python",
      "args": ["-m", "src.mcp"],
      "cwd": "/path/to/astra-gateway",
      "env": {
        "PYTHONPATH": "/path/to/astra-gateway"
      }
    }
  }
}
```

---

## Step 2 · 你的凭证（每次调用必须带上）

```
api_key:    <YOUR_ASTRA_API_KEY>
api_secret: <YOUR_ASTRA_API_SECRET>
```

> ⚠️ 这组凭证是你专属的，不要泄露、不要写入公开文件。

---

## Step 3 · 发一条测试消息（验证链路）

调用 MCP 工具 `send_message`，参数：

| 参数 | 值 |
|---|---|
| `api_key` | Step 2 的 api_key |
| `api_secret` | Step 2 的 api_secret |
| `bot_id` | `ops` |
| `chat_id` | `<YOUR_CHAT_ID>` |
| `message_type` | `card` |
| `content` | `{"title":"Antigravity 报到","content":"我是 Antigravity，已完成 MCP 接入。"}` |

**预期返回**：

```json
{"success": true, "message_id": "msg_xxx", "status": "sent"}
```

且 ops 私聊会收到一张卡片。收到即接入成功。

---

## Step 4 · 日常使用模板

之后任何要回传飞书的内容，调用 `send_message`：

- `bot_id` 固定 `ops`
- `chat_id` 固定 `<YOUR_CHAT_ID>`
- `api_key` / `api_secret` 每次必带

### 发纯文本

```
message_type: text
content:      "你好，这是 Antigravity 的回复"
```

### 发卡片（推荐，支持 markdown）

```
message_type: card
content:      {"title":"任务完成","content":"## 结果\n\n..."}
```

### 发本地文件

```
message_type: file
content:      "文件说明"
file_path:    "/absolute/path/to/file"
```

### 发图片

```
message_type: image
content:      "图片说明"
file_path:    "/absolute/path/to/image.png"
```

---

## 可用 MCP 工具

通过 `astra-gateway` MCP，你可调用：

| 工具 | 用途 |
|---|---|
| `send_message` | 发消息（text / card / image / file / audio / video）|
| `publish_doc` | 把本地 markdown 文件发布为飞书文档 |
| `list_bots` | 列出所有活跃 bot |
| `get_bot` | 查询某个 bot 详情 |

> 你只绑定了 `ops` bot，其他 bot 调用 `send_message` 会被权限拒绝。

---

## 故障排查

| 现象 | 排查 |
|---|---|
| 认证失败 / 401 | 检查 api_key / api_secret 是否完整复制（不带空格）|
| MCP 连接不上 | 确认 `cwd` 路径存在、`venv/bin/python` 可执行 |
| 权限不足 | 确认 `bot_id` 用的是 `ops`（你只绑定这一个）|
| 调用没反应 | 检查 `message_type` 与 `content` 格式是否匹配上表 |
| 卡片渲染异常 | `content` 必须是合法 JSON 字符串，含 `title` 和 `content` 两个键 |

---

## 反向链路说明（你不需要主动管）

飞书用户消息 → `ops` bot → RPA 剪贴板注入到你的输入框。

这条由 gateway 自动完成。你只需在被触发后正常工作，**完成后用 `send_message` 把结果回传**即可——不要尝试解析终端输出或捕获 stdout，回传走 MCP 才是正确路径。

---

## 一句话总结

> 被触发 → 干活 → `send_message(bot_id=ops, chat_id=oc_86425995..., 凭证)` 回传结果。
