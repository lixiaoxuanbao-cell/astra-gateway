---
title: Bot 统一方案 — 开发计划
source: docs/plans/bot_solution_dev_plan_20260324.md
type: plan
status: active
version: "2.0"
created: 2026-03-24
updated: 2026-03-24
owner: astra
project: astra_gateway
parent: docs/design/bot_solution_v3_20260324.md
---

# Bot 统一方案 — 开发计划 v2.0

> 基于 [bot_solution_v3_20260324.md](../design/bot_solution_v3_20260324.md)，拆分至最小开发颗粒度。
>
> **开发流程**：每个任务使用 `/implement` 命令执行（参见 `.agents/workflows/implement.md`）
>
> **完成后审查**：每批次完成后使用 `/review` 命令审查

---

## 总览

- **总任务数**：43 个原子任务
- **并行泳道**：最多 4 条并行线
- **批次数**：6 批
- **关键路径**：1A→1B → 2A → 3A→3B（5 步串行）

---

## 依赖关系全景图

```mermaid
graph TD
    subgraph "Batch 1 — 基础模型（全部可并行）"
        T1A[1A: GatewaySession ORM]
        T1B[1B: gateway_sessions 迁移]
        T1C[1C: ReceivedMessage 加字段]
        T1D[1D: ReceivedMessage 迁移]
        T1E[1E: Consumer.is_default]
        T1F[1F: Consumer 迁移]
        T1G[1G: MessageContext 数据类]
        T1H[1H: 飞书收到消息的 parent_id 传递修复]
        T1I[1I: reply_message 实现]
        T1J[1J: sender reply 集成]
        T1A --> T1B
        T1C --> T1D
        T1E --> T1F
        T1I --> T1J
    end

    subgraph "Batch 2 — 路由核心（依赖 Batch 1）"
        T2A[2A: SessionStore]
        T2B[2B: ConsumerResolver]
        T2C[2C: path_assembler context]
        T2D[2D: get_unprocessed_messages]
        T2E[2E: process_message context]
        T2F[2F: MCP 描述增强]
        T2G[2G: MCP 自动补全]
        T1B --> T2A
        T1F --> T2B
        T1G --> T2C
        T1G --> T2E
        T2C --> T2E
        T2D --> T2E
        T2A --> T2G
        T2B --> T2G
    end

    subgraph "Batch 3 — 路由集成（依赖 Batch 2）"
        T3A[3A: ChatIdResolver]
        T3B[3B: SenderService 集成]
        T3C[3C: FeishuSender 静默跳过]
        T3D[3D: WS 解析补字段]
        T3E[3E: WS 创建 Session]
        T3F[3F: 群聊自动注册]
        T2A --> T3A
        T2B --> T3A
        T3A --> T3B
        T3A --> T3C
        T2A --> T3E
        T2B --> T3F
        T3E --> T3F
    end

    subgraph "Batch 4 — 群聊增强"
        T4A[4A: ChatMember ORM]
        T4B[4B: chat_members 迁移]
        T4C[4C: ChatMemberService]
        T4D[4D: RPA sender_name]
        T4E[4E: MCP 群成员工具]
        T4F[4F: 注册触发同步]
        T4A --> T4B
        T4B --> T4C
        T4C --> T4E
        T4C --> T4F
        T3F --> T4F
    end

    subgraph "Batch 5 — 技术债务（与 B4 并行）"
        T5A[5A: WS 去 JSON]
        T5B[5B: start_ws 去 JSON]
        T5C[5C: SenderService from_db]
        T5D[5D: BotConfig 重命名]
        T5E[5E: astra 硬编码清理]
        T5F[5F: Bot API 路由+安全]
        T5A --> T5D
    end

    subgraph "Batch 6 — MCP 管理 + 清理"
        T6A[6A: BotService 写方法]
        T6B[6B: MCP Bot 工具]
        T6C[6C: MCP 绑定工具]
        T6D[6D: 废弃清理]
        T6A --> T6B
        T6A --> T6C
        T6B --> T6D
    end
```

---

## Batch 1 — 基础模型 + 必修 Bug

> 无外部依赖，4 条并行泳道。

### [x] 1A — GatewaySession ORM 模型

- **文件**: `src/models/gateway_session.py` 🆕
- **风格参考**: 先阅读 `src/models/consumer_bot_binding.py`
- **设计参考**: `bot_solution_v3_20260324.md` §3.4
- **必须实现**:
  - `GatewaySession` class 继承 `Base`
  - `__tablename__ = 'gateway_sessions'`
  - 11 个字段：`id`, `session_id`, `bot_id`, `channel_code`, `chat_id`, `chat_type`, `consumer_id`, `consumer_session_id`, `status`, `ttl_minutes`, `created_at`, `last_active_at`
  - 2 组复合索引：`(bot_id, chat_id)`, `(consumer_id, status)`
  - `session_id` 自动生成 `gw_sess_{uuid}`
  - `__repr__` 方法
- **禁止**: `pass` 占位、缺少字段
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.models.gateway_session import GatewaySession
  cols = [c.name for c in GatewaySession.__table__.columns]
  assert 'session_id' in cols, 'missing session_id'
  assert 'bot_id' in cols, 'missing bot_id'
  assert 'chat_id' in cols, 'missing chat_id'
  assert 'consumer_id' in cols, 'missing consumer_id'
  assert 'consumer_session_id' in cols, 'missing consumer_session_id'
  assert len(cols) >= 11, f'expected >=11 cols, got {len(cols)}'
  print(f'✅ GatewaySession OK, {len(cols)} columns: {cols}')
  "
  ```

---

### [x] 1B — gateway_sessions 迁移脚本

- **文件**: `database/migrations/008_add_gateway_sessions.py` 🆕
- **依赖**: 1A
- **必须实现**: CREATE TABLE `gateway_sessions`，所有字段和索引
- **禁止**: 使用 `pass` 体、遗漏索引
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  import importlib.util
  spec = importlib.util.spec_from_file_location('m', 'database/migrations/008_add_gateway_sessions.py')
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  assert hasattr(mod, 'upgrade'), 'missing upgrade()'
  assert hasattr(mod, 'downgrade'), 'missing downgrade()'
  print('✅ Migration script OK')
  "
  ```

---

### [x] 1C — ReceivedMessage 路由模型扩展

- **文件**: `src/models/received_message.py`
- **前置操作**: 完整阅读该文件
- **设计参考**: `bot_solution_v3_20260324.md` §3.5
- **必须实现**: 新增 `parent_id`, `chat_type`, `sender_name`, `channel_code`, `session_id` 字段
- **禁止**: 修改已有字段定义
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.models.received_message import ReceivedMessage
  cols = [c.name for c in ReceivedMessage.__table__.columns]
  for f in ['parent_id', 'chat_type', 'sender_name', 'channel_code', 'session_id']:
      assert f in cols, f'missing {f}'
  print(f'✅ ReceivedMessage OK, new fields present')
  "
  ```

---

### [x] 1D — received_messages 迁移脚本

- **文件**: `database/migrations/008_add_gateway_sessions.py`（合并到同一迁移）
- **依赖**: 1C
- **必须实现**: ALTER TABLE `received_messages` 添加 5 个 nullable 字段
- **验收命令**: 与 1B 共用迁移文件，1B 验收命令检查

---

### [x] 1E — Consumer 新增 is_default 字段

- **文件**: `src/models/consumer.py`
- **前置操作**: 完整阅读该文件
- **设计参考**: `bot_solution_v3_20260324.md` §3.6
- **必须实现**: `is_default = Column(Boolean, server_default='false', nullable=False, index=True)`
- **禁止**: 改动已有字段
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.models.consumer import Consumer
  cols = [c.name for c in Consumer.__table__.columns]
  assert 'is_default' in cols, 'missing is_default'
  print('✅ Consumer.is_default OK')
  "
  ```

---

### [x] 1F — consumers 迁移脚本

- **文件**: `database/migrations/008_add_gateway_sessions.py`（合并）
- **依赖**: 1E
- **必须实现**: ALTER TABLE `consumers` ADD COLUMN `is_default`

---

### [x] 1G — MessageContext 数据类

- **文件**: `src/models/routing.py` 🆕
- **风格参考**: 先阅读 `src/models/received_message.py` dataclass 风格
- **设计参考**: `bot_solution_v3_20260324.md` §3.8
- **必须实现**:
  - `@dataclass(frozen=True)` 的 `MessageContext`
  - 11 个字段：`chat_id`, `bot_id`, `channel_code`, `chat_type`, `sender_id`, `sender_name`, `thread_id`, `message_id`, `parent_id`, `consumer_id`, `session_id`
  - `to_injection_text()` 方法生成路由上下文文本块
- **禁止**: 可变 dataclass
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.models.routing import MessageContext
  ctx = MessageContext(chat_id='oc_test', bot_id='astra', channel_code=1)
  assert ctx.chat_id == 'oc_test'
  assert ctx.bot_id == 'astra'
  text = ctx.to_injection_text()
  assert 'chat_id' in text
  assert 'bot_id' in text
  print(f'✅ MessageContext OK')
  print(f'Injection text preview:\n{text[:200]}')
  "
  ```

---

### [x] 1H — 飞书收到消息的 parent_id 传递

- **文件**: `src/services/message_dispatcher.py`
- **前置操作**: 完整阅读该文件，定位 `_deliver()` 方法
- **设计参考**: `bot_solution_v3_20260324.md` §九 B1
- **必须实现**: `_deliver()` 中 `send_text()` 和 `send_card()` 调用时传递 `parent_id=dispatch_request.parent_id`
- **禁止**: 改动其他逻辑
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "parent_id" src/services/message_dispatcher.py | head -10
  # 应能看到 send_text 和 send_card 调用中包含 parent_id 参数
  ```

---

### [x] 1I — 飞书 ApiClient Reply 封装

- **文件**: `src/services/channels/feishu/api_client.py`
- **前置操作**: 完整阅读该文件，定位已有的空 reply 逻辑
- **设计参考**: `bot_solution_v3_20260324.md` §8.2
- **必须实现**:
  - `async def reply_message(self, parent_id, content, msg_type="text", at_user_ids=None) -> Optional[str]`
  - 调用飞书 `POST /open-apis/im/v1/messages/{parent_id}/reply`
  - 支持 text 和 interactive (card) 两种 msg_type
  - 返回 message_id
  - 错误处理 + 日志
- **禁止**: `pass` / `return None` 占位
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  import ast, inspect
  with open('src/services/channels/feishu/api_client.py') as f:
      tree = ast.parse(f.read())
  methods = [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
  assert 'reply_message' in methods, 'reply_message not found'
  # 检查不是空实现
  for node in ast.walk(tree):
      if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == 'reply_message':
          body_types = [type(s).__name__ for s in node.body if not isinstance(s, ast.Expr)]
          assert 'Pass' not in body_types, 'reply_message is empty (pass)'
          assert len(node.body) > 2, f'reply_message body too short ({len(node.body)} stmts)'
  print('✅ reply_message() implemented (not empty)')
  "
  ```

---

### [x] 1J — 飞书 Sender parent_id 路由

- **文件**: `src/services/channels/feishu/sender.py`
- **前置操作**: 完整阅读该文件
- **依赖**: 1I
- **必须实现**: 当 `message.parent_id` 存在且非空时，调用 `api_client.reply_message()` 而非 `send_message()`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "reply_message\|parent_id" src/services/channels/feishu/sender.py
  # 应能看到 parent_id 判断和 reply_message 调用
  ```

---

## Batch 2 — 路由核心链路

> 依赖 Batch 1 完成。

### [x] 2A — SessionStore 服务

- **文件**: `src/services/session_store.py` 🆕
- **风格参考**: 先阅读 `src/services/bot_service.py`
- **设计参考**: `bot_solution_v3_20260324.md` §4.2
- **依赖**: 1B
- **必须实现**:
  - `create_or_update(bot_id, chat_id, channel_code, chat_type) -> GatewaySession`
  - `get_active_session(bot_id, consumer_id=None) -> Optional[GatewaySession]`
  - `bind_consumer(session_id, consumer_id, consumer_session_id=None) -> None`
  - `mark_idle(session_id) -> None`
  - `mark_closed(session_id) -> None`
  - `cleanup_expired(ttl_minutes=60) -> int`
  - 每个方法有真实 DB 查询逻辑
- **禁止**: `pass` 占位、return mock 值
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.services.session_store import SessionStore
  import inspect
  methods = [m for m in dir(SessionStore) if not m.startswith('_')]
  for name in ['create_or_update', 'get_active_session', 'bind_consumer', 'mark_idle', 'mark_closed', 'cleanup_expired']:
      assert name in methods, f'missing method: {name}'
      source = inspect.getsource(getattr(SessionStore, name))
      assert 'pass' not in source.split('\"\"\"')[-1], f'{name} contains pass'
  print(f'✅ SessionStore OK, methods: {methods}')
  "
  ```

---

### [x] 2B — ConsumerResolver 服务

- **文件**: `src/services/consumer_resolver.py` 🆕
- **设计参考**: `bot_solution_v3_20260324.md` §4.4
- **依赖**: 1F
- **必须实现**:
  - `resolve(bot_id, session_id=None) -> Optional[str]`
  - 4 级优先级：session 绑定 → Bot 反查 ConsumerBotBinding → Consumer.is_default → Bot.owner_consumer_id
  - 每级均有真实 DB 查询
  - 解析成功后回写 session
  - 详细日志（哪一级命中）
- **禁止**: 硬编码返回值
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.services.consumer_resolver import ConsumerResolver
  import inspect
  source = inspect.getsource(ConsumerResolver.resolve)
  assert 'pass' not in source.split('\"\"\"')[-1], 'resolve() is empty'
  assert 'owner_consumer_id' in source, 'missing level 4 (owner_consumer_id)'
  assert 'is_default' in source, 'missing level 3 (is_default)'
  print('✅ ConsumerResolver.resolve() has real implementation')
  "
  ```

---

### [x] 2C — path_assembler 增加 context 参数

- **文件**: `src/processors/path_assembler.py`
- **前置操作**: 完整阅读该文件
- **设计参考**: `bot_solution_v3_20260324.md` §5.3
- **依赖**: 1G
- **必须实现**:
  - `assemble_injection_text()` 增加 `context: Optional[MessageContext] = None` 参数
  - 当 context 不为 None 时，在注入文本头部插入路由上下文块
  - 保持现有调用方的兼容性（context 默认 None）
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  import inspect
  from src.processors.path_assembler import assemble_injection_text
  sig = inspect.signature(assemble_injection_text)
  assert 'context' in sig.parameters, 'missing context parameter'
  print(f'✅ assemble_injection_text signature: {sig}')
  "
  ```

---

### [x] 2D — get_unprocessed_messages 补充字段

- **文件**: `src/processors/base_rpa.py`
- **前置操作**: 完整阅读该文件，定位 `get_unprocessed_messages()`
- **设计参考**: `bot_solution_v3_20260324.md` §九 B3
- **必须实现**: 返回字典增加 `bot_id`, `sender_id`, `session_id`, `parent_id`, `chat_type` 字段
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -A 30 "def get_unprocessed_messages" src/processors/base_rpa.py | grep -E "bot_id|sender_id|session_id|parent_id|chat_type"
  # 应能看到这些字段被添加到返回字典中
  ```

---

### [x] 2E — process_message 构造 MessageContext

- **文件**: `src/processors/base_rpa.py`
- **依赖**: 2C, 2D
- **必须实现**: 在 `process_message()` 中从消息字典构造 `MessageContext`，传入 `assemble_injection_text()`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "MessageContext" src/processors/base_rpa.py
  # 应能看到 import 和构造调用
  ```

---

### [x] 2F — MCP send_message 描述增强

- **文件**: `src/mcp/mcp_server.py`
- **前置操作**: 完整阅读该文件，定位 send_message 工具定义
- **必须实现**: `chat_id` 描述改强化措辞 + 新增 `parent_id` 和 `at_user_ids` 参数
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -A 5 "parent_id\|at_user_ids" src/mcp/mcp_server.py | head -20
  ```

---

### [x] 2G — MCP send_message 自动补全 chat_id

- **文件**: `src/mcp/mcp_server.py`
- **依赖**: 2A, 2B
- **设计参考**: `bot_solution_v3_20260324.md` §5.4 降级策略
- **必须实现**:
  - chat_id 缺失时查 SessionStore → ConsumerBotBinding → 静默跳过
  - 日志记录补全来源（session_binding / default_binding / silent_skip）
- **禁止**: 降级到 bot 默认窗口
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "session_store\|SessionStore\|silent_skip\|resolve" src/mcp/mcp_server.py | head -10
  ```

---

## Batch 3 — 路由集成 + 群聊

> 依赖 Batch 2 完成。

### [ ] 3A — ChatIdResolver 出站路由器

- **文件**: `src/services/chat_id_resolver.py` 🆕
- **设计参考**: `bot_solution_v3_20260324.md` §4.3（注意与 `src/core/message_router.py` 入站路由的区别）
- **依赖**: 2A, 2B
- **必须实现**:
  - `resolve_chat_id(bot_id, chat_id=None, session_id=None, consumer_id=None) -> Optional[str]`
  - 5 级优先级（显式 → session → thread_id → 默认绑定 → None）
  - 日志记录命中级别
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.services.chat_id_resolver import ChatIdResolver
  import inspect
  source = inspect.getsource(ChatIdResolver.resolve_chat_id)
  assert 'pass' not in source.split('\"\"\"')[-1], 'resolve_chat_id is empty'
  print('✅ ChatIdResolver OK')
  "
  ```

---

### [ ] 3B — SenderService 集成 ChatIdResolver

- **文件**: `src/services/sender_service.py`
- **前置操作**: 完整阅读该文件
- **依赖**: 3A
- **必须实现**: `send_text/send_card` 调用前，如 chat_id 缺失则通过 ChatIdResolver 补全
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "ChatIdResolver\|resolve_chat_id" src/services/sender_service.py
  ```

---

### [ ] 3C — FeishuSender 静默跳过

- **文件**: `src/services/channels/feishu/sender.py`
- **依赖**: 3A
- **必须实现**: `_resolve_receiver()` 中 chat_id 最终为空时返回成功（不发送），替代降级到默认窗口
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -A 10 "def _resolve_receiver" src/services/channels/feishu/sender.py | grep -E "return True|return.*success"
  ```

---

### [x] 3D — WebSocket 解析补充新字段

- **文件**: `src/services/channels/feishu/websocket_client.py`
- **前置操作**: 完整阅读 `_parse_websocket_event()`
- **必须实现**: 提取 `parent_id`, `chat_type`, `sender_name` 并存入 ReceivedMessage
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -A 20 "def _parse_websocket_event" src/services/channels/feishu/websocket_client.py | grep -E "parent_id|chat_type|sender_name"
  ```

---

### [x] 3E — WebSocket 创建/更新 GatewaySession

- **文件**: `src/services/channels/feishu/websocket_client.py`
- **依赖**: 2A
- **必须实现**: 消息入库后调用 `SessionStore.create_or_update()`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "create_or_update" src/services/channels/feishu/websocket_client.py
  ```

---

### [x] 3F — 群聊自动注册服务

- **文件**: `src/services/chat_registration.py` 🆕
- **设计参考**: `bot_solution_v3_20260324.md` §七
- **依赖**: 2B, 3E
- **必须实现**:
  - 检查 `(bot_id, chat_id)` 是否在 ConsumerBotBinding
  - 不存在则：ConsumerResolver → 创建绑定 → 创建 Chat → 通知管理员
  - 安全控制：每 bot 最大群数限制、仅群聊自动注册
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.services.chat_registration import ChatRegistrationService
  import inspect
  methods = [m for m in dir(ChatRegistrationService) if not m.startswith('_')]
  print(f'✅ ChatRegistrationService methods: {methods}')
  "
  ```

---

## Batch 4 — 群聊增强

### [x] 4A — ChatMember ORM 模型

- **文件**: `src/models/chat_member.py` 🆕
- **设计参考**: `bot_solution_v3_20260324.md` §3.7
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.models.chat_member import ChatMember
  cols = [c.name for c in ChatMember.__table__.columns]
  assert 'user_id' in cols and 'chat_id' in cols
  print(f'✅ ChatMember OK, {len(cols)} columns')
  "
  ```

### [x] 4B — chat_members 迁移脚本
- **依赖**: 4A
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && ls database/migrations/*chat_members*.py
  ```

### [x] 4C — ChatMemberService
- **文件**: `src/services/chat_member_service.py` 🆕
- **依赖**: 4B
- **必须实现**: `sync_members`, `get_members`, `find_member_by_id`, `find_member_by_name`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.services.chat_member_service import ChatMemberService
  methods = dir(ChatMemberService)
  for m in ['sync_members', 'get_members', 'find_member_by_id', 'find_member_by_name']:
      assert m in methods, f'Missing {m}'
  print('✅ ChatMemberService OK')
  "
  ```

### [x] 4D — RPA 注入 sender_name + parent_id 展示
- **文件**: `src/processors/path_assembler.py`
- **依赖**: 2C
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -E "sender_name|parent_id" src/processors/path_assembler.py
  ```

### [x] 4E — MCP 群成员工具
- **文件**: `src/mcp/mcp_server.py`
- **依赖**: 4C
- **必须实现**: `get_chat_members`, `sync_chat_members`, `get_chat_info`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -E "get_chat_members|sync_chat_members|get_chat_info" src/mcp/mcp_server.py
  ```

### [x] 4F — 群聊注册触发成员同步
- **文件**: `src/services/chat_registration.py`
- **依赖**: 3F, 4C
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "sync_members" src/services/chat_registration.py
  ```

---

## Batch 5 — 技术债务清理（与 Batch 4 并行）

### [x] 5A — WebSocket 去 JSON 硬依赖
- **文件**: `src/services/channels/feishu/websocket_client.py`
- **必须实现**: 构造函数改为接受 `List[Bot]`，从 DB 加载凭证
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "bot_config.json" src/services/channels/feishu/websocket_client.py || echo "✅ No JSON config found"
  ```

### [x] 5B — start_websocket_receiver 去 JSON 硬依赖
- **文件**: `scripts/start_websocket_receiver.py`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "bot_config.json" scripts/start_websocket_receiver.py || echo "✅ No JSON config found"
  ```

### [x] 5C — SenderService initialize_from_db()
- **文件**: `src/services/sender_service.py`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "initialize_from_db" src/services/sender_service.py
  ```

### [x] 5D — BotConfig → WsBotRuntime 重命名
- **文件**: `src/services/channels/feishu/websocket_client.py`
- **依赖**: 5A
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "WsBotRuntime" src/services/channels/feishu/websocket_client.py
  ```

### [x] 5E — "astra" 残留硬编码清理
- **文件**: 多文件 (3 处)
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -rn "\"astra\"" src/services/ | grep -v "test" || echo "✅ Clean"
  ```

### [x] 5F — Bot REST API 注册路由 + 安全修复
- **文件**: `src/api/v1/bots.py` + `src/api/v1/__init__.py`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -n "router.include_router(bots.router" src/api/v1/__init__.py
  ```

---

## Batch 6 — MCP Bot 管理 + 清理

### [ ] 6A — BotService 新增写方法
- **文件**: `src/services/bot_service.py`
- **必须实现**: `register_bot`, `update_bot`, `deactivate_bot`, `bind_consumer`, `unbind_consumer`, `set_default_binding`, `get_bots_by_chat`, `get_consumers_by_bot`
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && python -c "
  from src.services.bot_service import BotService
  methods = dir(BotService)
  for m in ['register_bot', 'bind_consumer']:
      assert m in methods, f'Missing {m}'
  print('✅ BotService API OK')
  "
  ```

### [x] 6B — MCP Bot 管理工具
- **文件**: `src/mcp/mcp_server.py`
- **依赖**: 6A
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -E "register_bot|deactivate_bot" src/mcp/mcp_server.py
  ```

### [x] 6C — MCP 绑定管理工具
- **文件**: `src/mcp/mcp_server.py`
- **依赖**: 6A
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && grep -E "bind_consumer|unbind_consumer" src/mcp/mcp_server.py
  ```

### [x] 6D — 废弃清理
- **涉及**: 废弃 `Consumer.allowed_bots` + 删除 `consumer_bot_mapping.py` + 修复 `register_astra_bot.py`
- **依赖**: 6B
- **验收命令**:
  ```bash
  cd /path/to/astra-gateway && test ! -f src/models/consumer_bot_mapping.py && echo "✅ Mapping deleted"
  ```

---

## 验证检查点

| 检查点 | 时机 | 验证方式 | 通过标准 |
|--------|------|----------|----------|
| **CP1** | Batch 1 完成 | 所有验收命令通过 + `/review` | 10/10 任务 ✅ |
| **CP2** | Batch 2 完成 | MCP send_message 模拟调用日志 | chat_id 自动补全日志可见 |
| **CP3** ⭐ | Batch 3 完成 | **端到端**：飞书发消息 → 回复返回正确窗口 | 路由准确率 100% |
| **CP4** | Batch 4 完成 | 群聊自动注册 + 成员同步 | 新群首条消息可正常交互 |
| **CP5** | Batch 5 完成 | 删除 bot_config.json 后重启服务 | 服务正常启动 |
| **CP6** | Batch 6 完成 | MCP 工具全量调用验证 | 所有工具返回正确结果 |

---

## 关键路径

```
1A→1B → 2A → 3A→3B → CP3（核心路由修复完成）
```

**最长串行链 = 5 步**，完成后路由问题即解决。
