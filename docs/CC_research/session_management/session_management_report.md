---
title: 会话管理系统架构报告
source: docs/CC_research/session_management/session_management_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# 会话管理系统架构报告

## 一、状态管理架构

### 1.1 模块单例模式

**文件**: `/src/bootstrap/state.ts`

使用模块级单例管理全局状态：

```typescript
// 模块级状态（非 React 状态）
let sessionId: string | null = null
let projectDir: string | null = null
let conversation: Conversation | null = null
let messages: Message[] = []
let pendingUserMessages: UserMessage[] = []

// Getter/Setter 模式
export function getSessionId(): string | null { return sessionId }
export function setSessionId(id: string | null) { sessionId = id }

export function getProjectDir(): string | null { return projectDir }
export function setProjectDir(dir: string | null) { projectDir = dir }
```

### 1.2 React Context + External Store

**文件**: `/src/state/AppState.tsx`

React Context 包装外部 store，符合 React 并发模式：

```typescript
export function AppStateProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useSyncExternalStore(
    subscribe,      // 订阅外部 store 变化
    getSnapshot,    // 获取当前快照
    getServerSnapshot // SSR 支持
  )

  return (
    <AppStateContext.Provider value={{ state, setState }}>
      {children}
    </AppStateContext.Provider>
  )
}

// 订阅函数：返回 unsubscribe
function subscribe(callback: () => void) {
  return stateChangeEmitter.subscribe(callback)
}

// 快照函数：返回不可变快照
function getSnapshot() {
  return {
    sessionId: getSessionId(),
    projectDir: getProjectDir(),
    messages: getMessages(),
    // ... 其他状态字段
  }
}
```

### 1.3 Signal 模式

**无状态事件通知**，用于 UI 组件解耦：

```typescript
// 事件发射器（不携带状态）
const stateChangeEmitter = new EventEmitter()
const messageAddedEmitter = new EventEmitter()

// 组件订阅信号
useEffect(() => {
  const unsubscribe = messageAddedEmitter.subscribe(() => {
    // 触发重新获取快照
    forceUpdate()
  })
  return unsubscribe
}, [])
```

## 二、会话持久化

### 2.1 JSONL Append-Only Log

**文件**: `/src/services/storage/conversationStorage.ts`

消息以 JSONL 格式追加存储，支持增量写入：

```typescript
// 每行一条 JSON 记录
// 格式: { uuid, type, parentUuid, timestamp, content, ... }

export async function appendMessage(
  conversationId: string,
  message: Message
): Promise<void> {
  const line = jsonStringify({
    uuid: message.uuid,
    type: message.type,
    parentUuid: message.parentUuid,
    timestamp: message.timestamp,
    content: message.content,
    // ... 其他字段
  })

  await fs.appendFile(
    getConversationFilePath(conversationId),
    line + '\n'
  )
}
```

### 2.2 parentUuid 链式结构

消息通过 `parentUuid` 形成树状结构，确保完整性：

```typescript
type Message = {
  uuid: string
  parentUuid: string | null  // 链接上一条消息
  type: 'user' | 'assistant' | 'system'
  timestamp: number
  content: ContentBlock[]
}

// 加载时重建链
export function loadConversation(id: string): Conversation {
  const lines = await fs.readFile(path).split('\n')
  const messages = lines.map(parseJSON)

  // 验证 parentUuid 链完整性
  for (let i = 1; i < messages.length; i++) {
    if (messages[i].parentUuid !== messages[i-1].uuid) {
      throw new Error('Chain integrity violated')
    }
  }

  return { id, messages }
}
```

### 2.3 跨项目 Resume

**文件**: `/src/commands/resume/`

支持跨项目恢复会话：

```typescript
// resume 流程
export async function loadConversationForResume(
  conversationId: string
): Promise<Conversation> {
  const conversation = await loadConversation(conversationId)

  // 检查项目路径变更
  const originalProjectDir = conversation.projectDir
  const currentProjectDir = process.cwd()

  if (originalProjectDir !== currentProjectDir) {
    // 选项 1: 在 worktree 中恢复
    if (conversation.gitWorktree) {
      return { ...conversation, projectDir: conversation.gitWorktree }
    }

    // 选项 2: 提示用户切换项目
    console.log(`Session was in ${originalProjectDir}`)
    console.log(`Current directory is ${currentProjectDir}`)
  }

  return conversation
}
```

## 三、会话切换机制

### 3.1 Atomic Session Switching

sessionId 和 projectDir **必须同时变更**：

```typescript
export function switchSession(
  newSessionId: string | null,
  newProjectDir: string | null
): void {
  // 原子切换：两个值同时更新
  sessionId = newSessionId
  projectDir = newProjectDir

  // 清空当前消息
  messages = []
  conversation = null

  // 发射状态变更信号
  stateChangeEmitter.emit()
}
```

### 3.2 会话状态恢复

```typescript
export async function restoreSessionState(
  conversation: Conversation
): Promise<void> {
  // 1. 原子切换 sessionId + projectDir
  switchSession(conversation.id, conversation.projectDir)

  // 2. 恢复消息
  messages = conversation.messages

  // 3. 恢复 cost 状态（累积）
  const previousCost = calculateSessionCost(conversation)
  costState.accumulatedInputTokens = previousCost.inputTokens
  costState.accumulatedOutputTokens = previousCost.outputTokens

  // 4. 重建 conversation 对象
  conversation = conversation

  // 5. 发射恢复完成信号
  stateChangeEmitter.emit()
}
```

## 四、Resume 流程

```
/resume [conversation id]
    │
    ▼
loadConversationForResume(id)
    ├── 从 JSONL 加载消息链
    ├── 验证 parentUuid 完整性
    └── 处理跨项目场景
    │
    ▼
switchSession(sessionId, projectDir)
    ├── 原子更新 sessionId + projectDir
    └── 清空当前状态
    │
    ▼
restoreSessionState(conversation)
    ├── 恢复消息列表
    ├── 恢复累积 cost
    └── 发射状态变更信号
    │
    ▼
REPL 继续执行
```

## 五、核心文件清单

| 文件 | 职责 |
|------|------|
| `/src/bootstrap/state.ts` | 模块级单例状态、getter/setter |
| `/src/state/AppState.tsx` | React Context Provider、external store |
| `/src/services/storage/conversationStorage.ts` | JSONL 持久化、消息链 |
| `/src/commands/resume/resume.ts` | Resume 流程入口 |
| `/src/commands/resume/loadConversation.ts` | 会话加载逻辑 |
| `/src/utils/sessionCost.ts` | 累积 cost 计算 |

## 六、对 Astra Gateway 的启示

### 6.1 状态管理模式

| CC_repo 模式 | Astra Gateway 应用 |
|-------------|-------------------|
| 模块单例 + React Context | FastAPI app.state + Redis 缓存 |
| Signal 模式 | WebSocket 事件发射，避免状态传递 |
| External Store Pattern | PostgreSQL 持久化 + 内存缓存 |

### 6.2 建议实现

```python
# astra_gateway 会话状态
from dataclasses import dataclass
from typing import Optional
import asyncio

@dataclass
class SessionState:
    session_id: Optional[str] = None
    project_dir: Optional[str] = None
    messages: list = []
    accumulated_cost: dict = {}

class SessionManager:
    _state: SessionState = SessionState()
    _change_callbacks: list = []

    def get_state(self) -> SessionState:
        return self._state

    def switch_session(self, session_id: Optional[str], project_dir: Optional[str]):
        # 原子切换
        self._state.session_id = session_id
        self._state.project_dir = project_dir
        self._state.messages = []
        self._notify_change()

    def subscribe(self, callback):
        self._change_callbacks.append(callback)
        return lambda: self._change_callbacks.remove(callback)

    def _notify_change(self):
        for cb in self._change_callbacks:
            asyncio.create_task(cb())
```

### 6.3 JSONL 持久化建议

```python
# astra_gateway 消息持久化
import json
from pathlib import Path

async def append_message(session_id: str, message: dict):
    line = json.dumps({
        'uuid': message['uuid'],
        'parent_uuid': message['parent_uuid'],
        'type': message['type'],
        'timestamp': message['timestamp'],
        'content': message['content'],
    })

    path = Path(f"data/sessions/{session_id}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)

    async with aiofiles.open(path, 'a') as f:
        await f.write(line + '\n')

async def load_session(session_id: str) -> list:
    path = Path(f"data/sessions/{session_id}.jsonl")
    messages = []

    async with aiofiles.open(path, 'r') as f:
        async for line in f:
            msg = json.loads(line)
            messages.append(msg)

    # 验证 parent_uuid 链
    for i in range(1, len(messages)):
        if messages[i]['parent_uuid'] != messages[i-1]['uuid']:
            raise ValueError("Chain integrity violated")

    return messages
```

### 6.4 关键设计要点

1. **原子切换**：sessionId + projectDir 必须同时更新
2. **Signal 模式**：无状态事件通知，组件自行获取最新快照
3. **parentUuid 链**：确保消息完整性，支持断点恢复
4. **累积 Cost**：跨 resume 保持 cost 累加
5. **跨项目支持**：检测 projectDir 变化，提供 worktree 或提示