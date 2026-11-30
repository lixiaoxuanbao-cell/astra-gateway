---
name: antigravity-session-routing
description: >-
  Manage Antigravity conversations and Astra Gateway Feishu routing. Use this skill
  when asked to list projects or conversations, create a new conversation under a
  specific project/workspace, bind or unbind a Feishu thread (root_id/message_id)
  to a conversation, update conversation aliases/bot mappings/active fallback/media
  workorder routing, or take over routing from an existing conversation (such as an
  Untitled Conversation).
---

# Antigravity 项目会话创建与 Thread 路由绑定指引

本技能用于将 **Antigravity 项目会话生命周期** 与 **Astra Gateway 五级飞书路由**（`P0 工单 -> P1 Thread 显式绑定 -> P2 话题血缘 -> P3 Bot 映射 -> P4 默认活跃兜底`）整合为单一可控流程。

## 暴露工具与调用优先级

1. **首选 MCP 工具（`astra-gateway` 服务，`antigravity_*`）**：
   - `antigravity_list_projects`：列出本机 Antigravity 已注册项目（`project_id`、`name`、`workspace_uris`）
   - `antigravity_list_conversations`：查看指定项目下的会话与别名/Bot/Thread/活跃兜底绑定状态
   - `antigravity_create_conversation`：在指定项目下创建新会话，并可一步绑定别名/Bot/Thread/活跃兜底/媒体工单或接管旧会话
   - `antigravity_bind_thread`：设置飞书 Thread ID（`root_id`/`parent_id`/`message_id`）与会话的 P1 显式绑定
   - `antigravity_unbind_thread`：解除飞书 Thread ID 绑定
   - `antigravity_bind_routing`：绑定/解绑别名、Bot、默认活跃兜底、媒体工单，或从旧会话 `takeover`
   - `antigravity_get_routing_status`：查看路由总览，或模拟某条消息的最终路由命中结果（`resolve_route`）

2. **CLI 兜底入口（任意项目目录下均可直接无交互执行）**：
   ```bash
   PY=<PROJECT_ROOT>/.venv/bin/python
   CLI=<PROJECT_ROOT>/scripts/session_manager.py
   ```
   > 若当前会话尚未刷新出 `antigravity_*` MCP 工具，直接通过终端调用上述 CLI（全功能与 MCP 完全一致，复用同一后端模块 `src.services.antigravity_session_service`）。

---

## 工作流 1：在指定项目下新建会话

> ⚠️ **严禁使用 `agentapi new-conversation` 创建项目会话**：该命令不支持指定 `projectEnvConfig` / 工作区，且强制发送首条消息。必须使用本工具通过 `StartCascade + projectEnvConfig` 创建。

1. **先确认目标项目**：
   - MCP：`antigravity_list_projects({})`
   - CLI：`$PY $CLI list-projects --json`
2. **创建项目绑定会话**：
   - **建空闲新会话（推荐，不触发飞书 `OrphanCompensator` 旁路发卡）**：
     - MCP：`antigravity_create_conversation({"project": "astra_gateway", "aliases": ["astra"]})`
     - CLI：`$PY $CLI create-conversation --project astra_gateway --alias astra --json`
   - **新建同时接管旧会话（例如替换庞大的 `Untitled Conversation`）**：
     - MCP：
       ```json
       {
         "project": "astra_gateway",
         "takeover_from": "<旧会话UUID>",
         "set_active": true,
         "bind_media_workorder": true
       }
       ```
     - CLI：
       ```bash
       $PY $CLI create-conversation --project astra_gateway --takeover-from <旧会话UUID> --set-active --bind-media --json
       ```
     - 若连历史 Thread 也一并迁到新会话，再追加 `include_threads_on_takeover: true`（或 `--include-threads`）。

---

## 工作流 2：设置 / 解除会话与飞书 Thread 绑定（P1 优先级）

Daemon 对每条飞书消息按 `P0 工单 -> P1 Thread 显式绑定 -> P2 DB 血缘 -> P3 Bot 映射 -> P4 活跃兜底` 解析。配置写入 `data/thread_conversation_map.json`（原子写入 + 文件锁），Daemon 实时读取生效。

1. **绑定 Thread 到会话或已注册别名**：
   - MCP：`antigravity_bind_thread({"thread_id": "om_xxx", "target": "astra_or_uuid", "chat_id": "oc_xxx", "bot_id": "ops"})`
   - CLI：`$PY $CLI bind-thread --thread-id om_xxx --target <会话UUID或别名> --chat-id oc_xxx --bot-id ops --json`
   - 若已知飞书根消息 `root_id` / `parent_id`，一并传入 `--root-id` / `--parent-id` 以双锚点写入。
2. **解除 Thread 绑定**：
   - MCP：`antigravity_unbind_thread({"thread_id": "om_xxx"})`
   - CLI：`$PY $CLI unbind-thread --thread-id om_xxx --json`
3. **查询特定会话下的 Thread 绑定**：
   - MCP：`antigravity_get_routing_status({"conversation_id": "<UUID>", "thread_limit": 30})`
   - CLI：`$PY $CLI list-threads --conversation-id <UUID> --json`
4. **飞书聊天内快捷指令（面向终端用户直接在话题中操作）**：
   - 在飞书指定话题内发送 `/bind <别名或UUID>`、`/unbind`、`/status`（由 `antigravity_daemon.py` 自动拦截并发送回执卡片）。

---

## 工作流 3：管理别名、Bot、媒体工单与默认活跃兜底

- **注册别名**（`data/conversation_aliases.json`）：
  - MCP：`antigravity_bind_routing({"action": "bind_alias", "alias": "example_project", "conversation_id": "<UUID>"})`
  - CLI：`$PY $CLI bind-alias --alias example_project --conversation-id <UUID> --json`
- **绑定 Bot**（`data/bot_conversation_map.json`）：
  - MCP：`antigravity_bind_routing({"action": "bind_bot", "bot_id": "ops", "conversation_id": "<UUID>"})`
  - CLI：`$PY $CLI bind-bot --bot-id ops --conversation-id <UUID> --json`
- **绑定默认活跃兜底**（`data/active_conversation.txt`，强制校验 UUID 防止脏字符串）：
  - MCP：`antigravity_bind_routing({"action": "bind_active", "conversation_id": "<UUID>"})`
  - CLI：`$PY $CLI bind-active --conversation-id <UUID> --json`
- **绑定媒体工单专属**（同步写入 `media` / `media_worker` 别名与 `media` / `media_workorder` Bot）：
  - MCP：`antigravity_bind_routing({"action": "bind_media", "conversation_id": "<UUID>"})`
  - CLI：`$PY $CLI bind-media --conversation-id <UUID> --json`

---

## 工作流 4：变更后必做的验证步骤

1. **查看全局路由状态与 Daemon 存活**：
   - MCP：`antigravity_get_routing_status({})`
   - CLI：`$PY $CLI status --json`（确认 `active_conversation_valid_uuid == true` 且 `daemon_running == true`）
2. **模拟路由命中校验**：
   - MCP：`antigravity_get_routing_status({"bot_id": "ops", "thread_id": "om_xxx", "message_type": "text"})`
   - CLI：`$PY $CLI resolve-route --bot-id ops --thread-id om_xxx --json`
3. **核对项目归属**：
   - MCP：`antigravity_list_conversations({"project": "astra_gateway", "limit": 10})`
   - CLI：`$PY $CLI list-conversations --project astra_gateway --limit 10 --json`
