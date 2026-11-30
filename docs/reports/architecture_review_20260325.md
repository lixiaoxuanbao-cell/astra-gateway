---
title: Astra Gateway 架构审查报告
source: docs/reports/architecture_review_20260325.md
type: report
status: active
version: "1.0"
created: 2026-03-25
updated: 2026-03-25
owner: astra
project: astra_gateway
review_cycle: adhoc
---

# Astra Gateway 架构审查报告

**审查日期**: 2026-03-25
**审查范围**: 完整业务流程实现与设计一致性
**审查重点**: A/B/C/D 四个核心问题

---

## 一、执行摘要

### 1.1 业务愿景

打造支持移动端会话控制的 **warp 工具**，为所有 AI 提供便捷的移动办公支持。

### 1.2 核心概念

| 概念 | 定义 | 示例 |
|------|------|------|
| **消费者** | 通用 AI 或编程 AI | Claude Code, Antigravity IDE, Cursor |
| **渠道** | 移动端 IM 工具 | 飞书、钉钉、微信、Telegram |
| **机器人** | IM 工具的 app 应用 | 飞书自建应用 |
| **对话** | 机器人获取信息的地方 | 群聊、单聊（都有 chat_id） |

### 1.3 审查结论

| 问题 | 严重度 | 状态 | 说明 |
|------|--------|------|------|
| A: consumer_id 逻辑 | **HIGH** | 🔄 待实现 | 固定使用 system_receiver |
| B: RPA 路由机制 | **MEDIUM** | ✅ **已解决** | consumers/ 迁移到 src/processors/，完成统一架构 |
| C: session_id 绑定 | **LOW** | ✅ 符合需求 | 已实现 |
| D: 出站凭证获取 | **HIGH** | 🔄 待实现 | 使用硬编码凭证 |

**更新记录（2026-03-25）**：
- ✅ 问题 B 已解决：consumers/ 目录已迁移到 src/processors/，实现统一的消费者架构
- ✅ 所有消费者现在继承 BaseRpa 基类，支持通过 RPA Manager 动态管理
- ⚠️ 问题 A 和 D 仍需实现（见后续章节）

---

## 二、问题 A：消息入库的 consumer_id 逻辑

### 2.1 需求描述

**期望行为**：
1. 根据接收到的消息解析出目标 consumer
2. 没有匹配时才使用默认 consumer（is_default=True）
3. 需要解析 mention 信息

### 2.2 当前实现

**代码位置**: `scripts/start_websocket_receiver.py:201-301`

```python
def save_message_to_db(message: UnifiedMessage, bot_name: str, sender_type: str = "user") -> None:
    # ...
    with get_db_session() as db:
        consumer_id = _get_or_create_consumer(db)  # ❌ 固定返回 system_receiver

        pg_msg = PGMessage(
            consumer_id=consumer_id,  # ❌ 固定使用 system_receiver
            bot_id=bot_name,
            # ...
        )
```

**问题**：
1. `_get_or_create_consumer(db)` 固定查找或创建 `system_receiver`
2. 没有使用 `ConsumerResolver` 来动态解析 consumer
3. mention 信息虽然已解析（在 UnifiedMessage.mentions），但没有用于 consumer 解析

### 2.3 设计方案中的机制

根据 `src/services/consumer_resolver.py`，应该有四级优先级：

```
Level 1: Session 绑定 (GatewaySession.consumer_id)
Level 2: ConsumerBotBinding 精确匹配
Level 3: Consumer.is_default = True
Level 4: Bot.owner_consumer_id 兜底
```

### 2.4 修改方案

**需要修改的文件**: `scripts/start_websocket_receiver.py`

```python
def save_message_to_db(message: UnifiedMessage, bot_name: str, sender_type: str = "user") -> None:
    with get_db_session() as db:
        # ✅ 使用 ConsumerResolver 解析 consumer
        from src.services.consumer_resolver import ConsumerResolver

        resolver = ConsumerResolver(db)
        session_id = message.raw_data.get("session_id")
        consumer_id = resolver.resolve(bot_id=bot_name, session_id=session_id)

        if not consumer_id:
            # 兜底：使用 system_receiver
            consumer_id = _get_or_create_consumer(db)
            logger.warning(f"[{bot_name}] No consumer resolved, using system_receiver")

        # mention 信息已在 UnifiedMessage.mentions 中解析
        # 可以在这里记录或用于进一步处理

        pg_msg = PGMessage(
            consumer_id=consumer_id,  # ✅ 动态解析的 consumer
            bot_id=bot_name,
            # ...
        )
```

### 2.5 mention 信息处理

**当前状态**: ✅ 已解析

**代码位置**: `src/services/channels/feishu/websocket_client.py`

- `_extract_text_from_content_safe()` 返回 `(text, mentions)`
- `UnifiedMessage.mentions` 字段已存在
- 两种格式都支持：
  - 旧格式: `<at user_id="xxx">name</at>`
  - 新格式: `message.mentions[]` 数组

**建议**: mention 信息可以用于：
- 识别 @提到的是哪个 AI consumer
- 记录到数据库的 content 字段
- 用于路由决策

---

## 三、问题 B：RPA 路由机制

### 3.1 需求描述

**期望架构**：
- **base_rpa**: 负责基础、共性工作（消息拉取、合并、去重、上下文获取）
- **专属 RPA**: 负责特定消费者的注入（claude_code_rpa, antigravity_ide_rpa）
- **路由器**: 根据消息的 consumer_id 分发到对应的专属 RPA

### 3.2 当前实现

**发现的 RPA 实现**:

| RPA | 位置 | 状态 |
|-----|------|------|
| claude_code_rpa | `src/processors/claude_code_rpa/__main__.py` | ✅ 已迁移 |
| antigravity_ide_rpa | `src/processors/antigravity_ide_rpa/__main__.py` | ✅ 已迁移 |
| base_rpa | `src/processors/base_rpa.py` | ✅ 存在 |

**RPA 类继承关系（2026-03-25 更新）**:

```python
# src/processors/claude_code_rpa/__main__.py
class ClaudeCodeRpa(BaseRpa):
    def __init__(self, bot_names=None):
        super().__init__(
            name="claude_code",
            poll_interval=5,
            bot_names=bot_names or ["astra"]  # ← 通过 RPA Manager 动态配置
        )

# 启动方式：
# python -m src.processors.claude_code_rpa
# 或：python scripts/rpa_manager.py start claude_code
```

### 3.3 问题分析

**当前架构**:
- 每个 RPA 实例直接继承 `BaseRPABridge`
- 在构造时指定 `bot_names` 或 `consumer_id`
- **每个 RPA 独立运行，单独轮询数据库**

**问题**:
1. **缺少路由器**: 没有 RPA Router 来分发消息
2. **重复轮询**: 每个 RPA 都独立查询数据库
3. **consumer_id 过滤**: 虽然有 `_get_effective_bot_ids()` 机制，但没有按 consumer_id 过滤

### 3.4 `_get_effective_bot_ids` 机制

**代码位置**: `src/processors/base_rpa.py:95-120`

```python
def _get_effective_bot_ids(self, db=None) -> list:
    # 优先级1: 直接传入的 bot_names
    if self.bot_names:
        return self.bot_names

    # 优先级2: 通过 consumer_id 从 bindings 表查询
    if not self.consumer_id:
        return []  # 无权限

    svc = get_bot_service(db)
    return svc.get_consumer_bot_ids(self.consumer_id)
```

**当前流程**:
```
ClaudeRPABridge(bot_names=["astra"])
    ↓
get_unprocessed_messages()
    ↓
query.filter(bot_id.in_(["astra"]))  ← 只过滤 bot_id
```

**缺失**: 没有按 `consumer_id` 过滤！

### 3.5 修改方案

**方案 A: 在 base_rpa 中添加 consumer_id 过滤**

```python
def get_unprocessed_messages(self) -> list:
    with get_db_session() as db:
        query = db.query(PGMessage).filter(PGMessage.status == "pending")

        # ✅ 新增：按 consumer_id 过滤
        if self.consumer_id:
            query = query.filter(PGMessage.consumer_id == self.consumer_id)

        # 原有的 bot_id 过滤
        effective_bot_ids = self._get_effective_bot_ids(db=db)
        query = query.filter(PGMessage.bot_id.in_(effective_bot_ids))
```

**方案 B: 创建 RPA Router（推荐）**

```python
# src/processors/rpa_router.py
class RPARouter:
    """RPA 路由器 - 根据消息的 consumer_id 分发到专属 RPA"""

    def __init__(self):
        self.rpa_instances = {}  # consumer_id -> RPA 实例

    def register_rpa(self, consumer_id: str, rpa_instance: BaseRPABridge):
        """注册 RPA 实例"""
        self.rpa_instances[consumer_id] = rpa_instance

    def route_and_dispatch(self):
        """路由并分发消息"""
        with get_db_session() as db:
            # 获取所有 pending 消息
            messages = db.query(PGMessage).filter(
                PGMessage.status == "pending"
            ).all()

            # 按 consumer_id 分组
            by_consumer = defaultdict(list)
            for msg in messages:
                by_consumer[msg.consumer_id].append(msg)

            # 分发到对应的 RPA
            for consumer_id, msgs in by_consumer.items():
                rpa = self.rpa_instances.get(consumer_id)
                if rpa:
                    rpa.process_batch(msgs)
```

### 3.6 实现状态

| 组件 | 状态 | 说明 |
|------|------|------|
| base_rpa | ✅ 已实现 | 负责消息拉取、合并、上下文获取 |
| claude_code_rpa | ✅ 已实现 | 继承 base_rpa，实现注入 |
| antigravity_ide_rpa | ✅ 已实现 | 继承 base_rpa，实现注入 |
| RPA Router | ❌ 未实现 | 需要新建 |

---

## 四、问题 C：session_id 绑定

### 4.1 需求描述

**需求**:
1. 在 consumer 中配置是否可以获取 AI session 字段
2. 如果可以，需要绑定 consumer 的 session_id
3. 为独立 session 处理独立会话做准备

### 4.2 当前实现

**session_id 保存**: ✅ 已实现

**代码位置**: `scripts/start_websocket_receiver.py:282`

```python
pg_msg = PGMessage(
    # ...
    session_id=message.raw_data.get("session_id")  # ✅ 保存 session_id
)
```

**数据库模型**: ✅ 已定义

**代码位置**: `src/models/received_message.py:59`

```python
session_id = Column(String(128), nullable=True, index=True)  # 网关会话 ID
```

### 4.3 GatewaySession 模型

**代码位置**: `src/models/gateway_session.py`

```python
class GatewaySession(Base):
    """网关会话模型"""
    __tablename__ = 'gateway_sessions'

    session_id = Column(String(64), unique=True, nullable=False)
    bot_id = Column(String(64), nullable=False)
    chat_id = Column(String(128), nullable=True)
    consumer_id = Column(String(64), nullable=True)  # ← 可选：绑定的消费者
    consumer_session_id = Column(String(128), nullable=True)  # ← 消费者侧会话 ID
    status = Column(String(16), server_default='active')
    # ...
```

### 4.4 SessionStore 服务

**代码位置**: `src/services/session_store.py`

```python
class SessionStore:
    def bind_consumer(
        self,
        session_id: str,
        consumer_id: str,
        consumer_session_id: Optional[str] = None,
    ) -> None:
        """将消费者绑定到会话"""
```

### 4.5 一致性检查

| 需求 | 实现状态 | 代码位置 |
|------|----------|----------|
| 保存 session_id 到消息 | ✅ 已实现 | `start_websocket_receiver.py:282` |
| GatewaySession.consumer_id 字段 | ✅ 已定义 | `gateway_session.py:44` |
| consumer_session_id 字段 | ✅ 已定义 | `gateway_session.py:45` |
| SessionStore.bind_consumer() | ✅ 已实现 | `session_store.py:132` |
| ConsumerResolver 四级优先级 | ✅ 已实现 | `consumer_resolver.py:35-128` |
| consumer 配置字段 | ⚠️ 缺失 | 需要添加 `can_capture_session` |

### 4.6 缺失部分

**需要在 Consumer 模型中添加**:

```python
# src/models/consumer.py
class Consumer(Base):
    # ...
    can_capture_session = Column(Boolean, server_default='false', nullable=False)
    # 当为 True 时，RPA 应该尝试捕获 AI 的 session_id 并绑定
```

---

## 五、问题 D：出站流程的凭证获取

### 5.1 需求描述

**期望行为**:
1. 不要从 MEMORY.md 硬编码获取凭证
2. 从 MessageContext 获取 consumer
3. 从数据库获取 api_key/api_secret
4. **区分两种凭证**:
   - **consumer 凭证**: 用于调用 MCP 服务的认证
   - **bot 凭证**: 用于发送消息到渠道（飞书的 app_id/app_secret）

### 5.2 当前实现

**MCP 调用流程**:

**代码位置**: `src/mcp/mcp_server.py:557-568`

```python
async def send_message(registry, args):
    # 1. 从参数获取凭证
    api_key = args.get("api_key")
    api_secret = args.get("api_secret")

    # 2. 认证
    consumer = registry.authenticate_consumer(api_key, api_secret)

    # 3. 权限验证
    if not registry.validate_consumer_access(consumer, bot_id, "send_message"):
        raise ValueError(f"Permission Denied...")
```

**问题**:
- 凭证从调用方传入（MEMORY.md 硬编码）
- 没有从 MessageContext 或数据库动态获取

### 5.3 两种凭证的区别

**当前混乱点**: 代码中混合使用两种凭证

| 凭证类型 | 用途 | 存储位置 | 示例 |
|----------|------|----------|------|
| **Consumer API Key/Secret** | MCP 调用认证 | `consumers.api_key/api_secret` | `claude_tsYQ...` |
| **Bot App ID/Secret** | 发送到渠道 | `bots.app_id/app_secret_encrypted` | `cli_a91...` |

### 5.4 修改方案

**方案 1: MessageContext 包含 consumer_id**

```python
# src/models/routing.py
@dataclass
class MessageContext:
    bot_id: str
    chat_id: str
    channel_code: int
    chat_type: str
    sender_id: str
    session_id: Optional[str] = None
    message_id: Optional[str] = None
    parent_id: Optional[str] = None
    consumer_id: Optional[str] = None  # ← 新增
```

**方案 2: MCP send_message 从 context 获取 consumer**

```python
# src/mcp/mcp_server.py
async def send_message(registry, args):
    # 尝试从 context 获取 consumer
    context = args.get("context")  # MessageContext JSON

    if context and context.get("consumer_id"):
        consumer_id = context["consumer_id"]
        consumer = db.query(Consumer).filter(
            Consumer.consumer_id == consumer_id
        ).first()
    else:
        # 兜底：从凭证认证
        api_key = args.get("api_key")
        api_secret = args.get("api_secret")
        consumer = registry.authenticate_consumer(api_key, api_secret)
```

**方案 3: Claude Code 调用时自动传递 context**

```python
# 当 Claude Code 决定发送消息时，它应该：
# 1. 从接收到的消息中获取 MessageContext
# 2. 在调用 send_message 时传递 context

# 调用示例
send_message(
    bot_id="astra",
    message_type="card",
    content={"title": "...", "content": "..."},
    context={
        "consumer_id": "claude_4128b6e6",
        "bot_id": "astra",
        "chat_id": "oc_xxx",
        # ...
    }
)
```

### 5.5 字段命名建议

为了避免混淆，建议明确区分：

| 当前命名 | 建议命名 | 用途 |
|----------|----------|------|
| `consumer.api_key` | `consumer.mcp_api_key` | Consumer 调用 MCP 的凭证 |
| `consumer.api_secret` | `consumer.mcp_api_secret` | Consumer 调用 MCP 的凭证 |
| `bot.app_id` | `bot.channel_app_id` | Bot 在渠道的 App ID |
| `bot.app_secret_encrypted` | `bot.channel_app_secret` | Bot 在渠道的 App Secret |

---

## 六、数据流完整时序图（修正后）

```
═══════════════════════════════════════════════════════════════════════════════
                          入站流程：飞书 → Claude Code（修正版）
═══════════════════════════════════════════════════════════════════════════════

飞书用户
    │
    │ ① 发送消息 (可能 @提到某个 AI)
    ▼
飞书服务器
    │
    │ ② WebSocket 推送
    ▼
───────────────────────────────────────────────────────────────────────────────
FeishuWebSocketClient
───────────────────────────────────────────────────────────────────────────────
    │
    │ ③ parse_message()
    │    → 提取 mentions[] (被 @的用户/AI)
    ▼
    │ UnifiedMessage {
    │   mentions: [{"user_id": "xxx", "name": "Claude"}],
    │   raw_data: {session_id, bot_name, parent_id, ...}
    │ }
    │
    │ ④ save_message_to_db()
    │    → ConsumerResolver.resolve(bot_id, session_id)  ✅ 修正：动态解析
    │    → consumer_id = (优先匹配 @mention 的 consumer)
    │    →                (或使用 session 绑定的)
    │    →                (或使用 bot 绑定的)
    │    →                (最后使用 is_default=True)
    ▼
PostgreSQL (received_messages 表)
    │
    │ 消息记录: {consumer_id, bot_id, status="pending", session_id, ...}
    ▼
───────────────────────────────────────────────────────────────────────────────
RPA Router (需要新建)
───────────────────────────────────────────────────────────────────────────────
    │
    │ ⑤ 按 consumer_id 分组消息
    │    pending_messages.groupby("consumer_id")
    ▼
    │
    │ ⑥ 路由到专属 RPA
    │    consumer_id="claude_4128b6e6" → ClaudeRPABridge
    │    consumer_id="antigravity_xxx"   → AntigravityRPABridge
    ▼
───────────────────────────────────────────────────────────────────────────────
专属 RPA (如 ClaudeRPABridge)
───────────────────────────────────────────────────────────────────────────────
    │
    │ ⑦ 注入前处理
    │    → assemble_injection_text(context)
    │    → context 包含: bot_id, chat_id, session_id, consumer_id ✅
    ▼
Claude Code
    │
    │ ⑧ 处理请求，决定回复
    │    → 持有 MessageContext (包含 consumer_id)
    ▼

═══════════════════════════════════════════════════════════════════════════════
                          出站流程：Claude Code → 飞书（修正版）
═══════════════════════════════════════════════════════════════════════════════

Claude Code
    │
    │ ① 调用 send_message()
    │    {
    │      bot_id: "astra",
    │      message_type: "card",
    │      content: {...},
    │      context: {consumer_id: "claude_4128b6e6", ...}  ✅ 传递 context
    │    }
    ▼
───────────────────────────────────────────────────────────────────────────────
MCP Server
───────────────────────────────────────────────────────────────────────────────
    │
    │ ② 从 context 获取 consumer_id
    │    consumer_id = context["consumer_id"]
    ▼
    │
    │ ③ 从数据库查询 consumer 凭证  ✅ 不再硬编码
    │    consumer = db.query(Consumer).get(consumer_id)
    │    mcp_api_key = consumer.mcp_api_key
    │    mcp_api_secret = consumer.mcp_api_secret
    ▼
    │
    │ ④ 认证 + 权限验证
    │    verify_api_secret(mcp_api_secret)
    │    validate_consumer_access(consumer, bot_id)
    ▼
    │
    │ ⑤ 获取 bot 凭证（用于发消息）  ✅ 区分两种凭证
    │    bot = db.query(Bot).get(bot_id)
    │    channel_app_id = bot.app_id
    │    channel_app_secret = bot.get_app_secret()
    ▼
    │
    │ ⑥ MessageDispatcher → FeishuSender
    │    → 使用 channel_app_id/channel_app_secret 发送到飞书
    ▼
飞书服务器
    │
    │ ⑦ 消息送达
    ▼
飞书用户
```

---

## 七、修改优先级与工作量估算

### 7.1 问题优先级

| 优先级 | 问题 | 预估工时 | 风险 |
|--------|------|----------|------|
| **P0** | D: 出站凭证获取 | 2天 | HIGH - 影响所有 MCP 调用 |
| **P0** | A: consumer_id 逻辑 | 1天 | MEDIUM - 影响消息路由 |
| **P1** | B: RPA Router | 3天 | MEDIUM - 影响多 RPA 场景 |
| **P2** | C: session 配置字段 | 0.5天 | LOW - 增强功能 |

### 7.2 修改清单

**P0 - 必须修复**:
1. [ ] 移除 MEMORY.md 中的硬编码凭证
2. [ ] MessageContext 添加 consumer_id 字段
3. [ ] MCP send_message 支持从 context 获取 consumer
4. [ ] save_message_to_db 使用 ConsumerResolver
5. [ ] 明确区分 consumer 凭证和 bot 凭证

**P1 - 应该修复**:
6. [ ] 创建 RPA Router 组件
7. [ ] 添加 consumer_id 过滤到 base_rpa
8. [ ] 重构 RPA 启动流程，统一由 Router 管理

**P2 - 可以延后**:
9. [ ] Consumer 添加 can_capture_session 字段
10. [ ] 实现自动捕获 AI session 的逻辑

---

## 八、待办事项

### 8.1 设计文档更新

- [ ] 更新 `bot_solution_v3_20260324.md`，添加 RPA Router 设计
- [ ] 更新 ERD，明确区分两种凭证类型
- [ ] 添加 consumer 凭证和 bot 凭证的命名规范

### 8.2 代码修改

- [ ] `scripts/start_websocket_receiver.py`: 使用 ConsumerResolver
- [ ] `src/models/routing.py`: MessageContext 添加 consumer_id
- [ ] `src/mcp/mcp_server.py`: 支持从 context 获取凭证
- [ ] `src/processors/base_rpa.py`: 添加 consumer_id 过滤
- [ ] `src/processors/rpa_router.py`: 新建 RPA Router

### 8.3 测试验证

- [ ] 单元测试：ConsumerResolver 四级优先级
- [ ] 单元测试：RPA Router 分发逻辑
- [ ] 集成测试：端到端消息流（飞书 → RPA → Claude → MCP → 飞书）

---

## 九、附录

### 9.1 相关文件清单

| 文件 | 说明 | 修改需求 |
|------|------|----------|
| `scripts/start_websocket_receiver.py` | WebSocket 消息接收 | P0: 使用 ConsumerResolver |
| `src/processors/base_rpa.py` | RPA 基类 | P1: 添加 consumer_id 过滤 |
| `src/processors/rpa_router.py` | RPA 路由器 | P1: 新建 |
| `src/processors/consumer_resolver.py` | Consumer 解析器 | P0: 确认已正确实现 |
| `src/mcp/mcp_server.py` | MCP 服务 | P0: 支持从 context 获取凭证 |
| `src/models/routing.py` | 路由上下文 | P0: 添加 consumer_id 字段 |
| `src/models/consumer.py` | Consumer 模型 | P2: 添加 can_capture_session |
| `src/processors/claude_code_rpa/__main__.py` | Claude RPA | ✅ 已迁移到 src/processors/ |
| `src/processors/antigravity_ide_rpa/__main__.py` | Antigravity RPA | ✅ 已迁移到 src/processors/ |

### 9.2 相关文档

- `docs/design/bot_solution_v3_20260324.md` - 机器人管理方案
- `docs/design/product_requirements_document_20260325.md` - 产品需求文档
- `docs/design/multi_bot_session_management_v2_20260324.md` - 会话管理方案

---

**报告结束**
