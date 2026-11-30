---
title: Bridge 远程控制架构报告
source: docs/CC_research/bridge_remote/bridge_remote_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# Bridge 远程控制架构报告

## 一、架构概览

CC_repo Bridge 实现本地 CLI 与远程客户端（claude.ai web/app）的双向通信。支持两个协议版本：

| 版本 | 传输 | 认证 | 架构 |
|------|------|------|------|
| **v1 (env-based)** | HybridTransport (WebSocket reads + POST writes) | OAuth + Work Secret | Environments API poll/dispatch layer |
| **v2 (env-less)** | SSETransport (reads) + CCRClient (writes) | OAuth → `/bridge` → worker_jwt | Direct session-ingress connection |

## 二、JWT 认证机制

### 2.1 Token 流程 (v2)

```
OAuth Token → POST /v1/code/sessions → session.id (cse_*)
             ↓
OAuth Token → POST /v1/code/sessions/{id}/bridge → {
               worker_jwt: string,      // JWT with session_id + worker role claims
               expires_in: number,      // TTL in seconds
               api_base_url: string,    // Session-ingress URL
               worker_epoch: number     // Monotonic epoch (bumped per /bridge call)
             }
             ↓
worker_jwt → SSETransport + CCRClient (Authorization: Bearer {worker_jwt})
```

### 2.2 JWT Payload 解析

```typescript
export function decodeJwtPayload(token: string): unknown | null {
  const jwt = token.startsWith('sk-ant-si-')
    ? token.slice('sk-ant-si-'.length)  // Strip session-ingress prefix
    : token
  const parts = jwt.split('.')
  // Standard JWT: header.payload.signature
  return jsonParse(Buffer.from(parts[1], 'base64url').toString('utf8'))
}
```

**关键 Claims**：
- `session_id` - 链接 JWT 到特定 session
- `exp` - 过期时间戳（Unix 秒）
- Worker role claim（由 server 验证）

### 2.3 Token 刷新调度器

```typescript
export function createTokenRefreshScheduler({
  getAccessToken,
  onRefresh,
  refreshBufferMs = 5 * 60 * 1000,  // 过期前 5min 刷新
}): {
  schedule(sessionId: string, token: string): void
  scheduleFromExpiresIn(sessionId: string, expiresInSeconds: number): void
  cancel(sessionId: string): void
  cancelAll(): void
}
```

**特性**：
- 过期前主动刷新（默认 5min buffer）
- Generation counter 用于 race-safe 取消
- 失败计数带重试（最多 3 次连续失败）
- 过期未知时回退 30min 间隔

### 2.4 Trusted Device Token

```typescript
export function getTrustedDeviceToken(): string | undefined {
  if (!isGateEnabled()) return undefined
  return readStoredToken()  // From keychain or CLAUDE_TRUSTED_DEVICE_TOKEN env
}
```

- 作为 `X-Trusted-Device-Token` header 发送，提升安全层级
- 90 天滚动过期，通过 `/login` 注册
- 存储在 macOS keychain（secureStorage）

## 三、远程控制协议

### 3.1 Session 生命周期 (v2)

```typescript
// Step 1: 创建 session
const sessionId = await createCodeSession(baseUrl, accessToken, title, timeoutMs, tags)
// Returns: cse_* session ID

// Step 2: 获取 bridge credentials
const credentials = await fetchRemoteCredentials(sessionId, baseUrl, accessToken, timeoutMs)
// Returns: { worker_jwt, expires_in, api_base_url, worker_epoch }

// Step 3: 构建传输
const transport = await createV2ReplTransport({
  sessionUrl: buildCCRv2SdkUrl(credentials.api_base_url, sessionId),
  ingressToken: credentials.worker_jwt,
  sessionId,
  epoch: credentials.worker_epoch,  // Each /bridge call bumps epoch
})

// Step 4: 连接回调 & 连接
wireTransportCallbacks()
transport.connect()
```

### 3.2 状态管理

```typescript
// Echo dedup（回声去重）
const recentPostedUUIDs = new BoundedUUIDSet(2000)  // Ring buffer
const recentInboundUUIDs = new BoundedUUIDSet(2000) // Re-delivery dedup

// FlushGate 用于历史刷洗顺序
const flushGate = new FlushGate<Message>()

// 状态标志
let initialFlushDone = false
let tornDown = false
let authRecoveryInFlight = false  // Serializes 401 recovery + proactive refresh
```

### 3.3 Control Request/Response 协议

```typescript
// Server → Client: control_request
switch (request.request.subtype) {
  case 'initialize':    // Respond with capabilities
  case 'set_model':     // Change model mid-session
  case 'set_max_thinking_tokens':  // Adjust thinking budget
  case 'set_permission_mode':      // Change permission mode (auto/accept/plan)
  case 'interrupt':     // Cancel current turn
}

// Client → Server: control_response
response = {
  type: 'control_response',
  response: {
    subtype: 'success' | 'error',
    request_id: string,
    response?: {...}  // For initialize
    error?: string    // For error subtype
  }
}
```

## 四、WebSocket 消息处理

### 4.1 传输接口

```typescript
export type ReplBridgeTransport = {
  write(message: StdoutMessage): Promise<void>
  writeBatch(messages: StdoutMessage[]): Promise<void>
  close(): void
  isConnectedStatus(): boolean
  getStateLabel(): string
  setOnData(callback: (data: string) => void): void
  setOnClose(callback: (closeCode?: number) => void): void
  setOnConnect(callback: () => void): void
  connect(): void
  getLastSequenceNum(): number  // SSE sequence for resume
  droppedBatchCount: number
  reportState(state: SessionState): void       // PUT /worker state
  reportMetadata(metadata: Record<string, unknown>): void
  reportDelivery(eventId: string, status: 'processing' | 'processed'): void
  flush(): Promise<void>
}
```

### 4.2 v2 Transport: SSETransport + CCRClient

```typescript
export async function createV2ReplTransport(opts): Promise<ReplBridgeTransport> {
  // SSE read path
  const sseUrl = new URL(sessionUrl)
  sseUrl.pathname += '/worker/events/stream'
  const sse = new SSETransport(sseUrl, {}, sessionId, undefined, initialSequenceNum, getAuthHeaders)

  // CCRClient write path
  const ccr = new CCRClient(sse, new URL(sessionUrl), {
    getAuthHeaders,
    heartbeatIntervalMs: 20_000,  // 3× margin under 60s TTL
    heartbeatJitterFraction: 0.1,
    onEpochMismatch: () => {  // 409 epoch superseded
      ccr.close()
      sse.close()
      onCloseCb?.(4090)
      throw new Error('epoch superseded')
    }
  })

  // Delivery ACK（防止重启时重新排队）
  sse.setOnEvent(event => {
    ccr.reportDelivery(event.event_id, 'received')
    ccr.reportDelivery(event.event_id, 'processed')
  })
}
```

### 4.3 消息解析与路由

```typescript
export function handleIngressMessage(
  data: string,
  recentPostedUUIDs: BoundedUUIDSet,  // Echo dedup
  recentInboundUUIDs: BoundedUUIDSet, // Re-delivery dedup
  onInboundMessage?: (msg: SDKMessage) => void,
  onPermissionResponse?: (response: SDKControlResponse) => void,
  onControlRequest?: (request: SDKControlRequest) => void,
): void {
  const parsed = normalizeControlMessageKeys(jsonParse(data))

  if (isSDKControlResponse(parsed)) {
    // 来自远程客户端的权限响应
    onPermissionResponse?.(parsed)
    return
  }

  if (isSDKControlRequest(parsed)) {
    // Server 控制请求（initialize, interrupt, set_model, 等）
    onControlRequest?.(parsed)
    return
  }

  if (isSDKMessage(parsed)) {
    // Echo dedup - 跳过我们发送的消息
    if (uuid && recentPostedUUIDs.has(uuid)) return
    // Re-delivery dedup
    if (uuid && recentInboundUUIDs.has(uuid)) return

    if (parsed.type === 'user') {
      recentInboundUUIDs.add(uuid)
      onInboundMessage?.(parsed)
    }
  }
}
```

## 五、配置参数

```typescript
export const DEFAULT_ENV_LESS_BRIDGE_CONFIG = {
  init_retry_max_attempts: 3,
  init_retry_base_delay_ms: 500,
  http_timeout_ms: 10_000,
  uuid_dedup_buffer_size: 2000,
  heartbeat_interval_ms: 20_000,      // 3× under 60s TTL
  heartbeat_jitter_fraction: 0.1,
  token_refresh_buffer_ms: 300_000,   // 5min before expiry
  teardown_archive_timeout_ms: 1500,
  connect_timeout_ms: 15_000,
}
```

## 六、对 Astra Gateway 的启示

### 6.1 集成点映射

| CC_repo 实现 | Astra Gateway 集成 |
|-------------|-------------------|
| OAuth → `/bridge` → worker_jwt | 实现 `/bridge` endpoint 或使用现有 session tokens |
| SSETransport + CCRClient | WebSocket adapter 带 SSE-like event delivery |
| peerSessions.ts stub | 需要活动 session tracking map |
| control_request/response | 实现 initialize, interrupt, set_model handlers |
| BoundedUUIDSet ring buffer | 为双向消息实现 UUID tracking |
| worker_epoch | Session versioning 用于 reconnect 检测 |
| 20s heartbeat with jitter | 实现周期性状态更新 |
| X-Trusted-Device-Token | Optional elevated security tier |

### 6.2 建议实现

```python
# astra_gateway 远程控制
from dataclasses import dataclass
from typing import Optional
import asyncio

@dataclass
class BridgeCredentials:
    worker_jwt: str
    expires_in: int
    api_base_url: str
    worker_epoch: int

class BoundedUUIDSet:
    """Ring buffer for UUID deduplication"""
    def __init__(self, max_size: int = 2000):
        self._set = set()
        self._list = []
        self._max_size = max_size

    def add(self, uuid: str):
        if uuid in self._set:
            return
        self._set.add(uuid)
        self._list.append(uuid)
        if len(self._list) > self._max_size:
            oldest = self._list.pop(0)
            self._set.remove(oldest)

    def has(self, uuid: str) -> bool:
        return uuid in self._set

class RemoteBridge:
    recent_posted_uuids = BoundedUUIDSet(2000)
    recent_inbound_uuids = BoundedUUIDSet(2000)

    async def handle_message(self, data: str):
        parsed = json.loads(data)

        # Control response handling
        if parsed.get('type') == 'control_response':
            await self._handle_permission_response(parsed)
            return

        # Control request handling
        if parsed.get('type') == 'control_request':
            await self._handle_control_request(parsed)
            return

        # Message dedup
        uuid = parsed.get('uuid')
        if uuid:
            if self.recent_posted_uuids.has(uuid):
                return  # Echo dedup
            if self.recent_inbound_uuids.has(uuid):
                return  # Re-delivery dedup
            self.recent_inbound_uuids.add(uuid)

        await self._process_inbound_message(parsed)
```

## 七、核心文件清单

| 文件 | 职责 |
|------|------|
| `/src/bridge/jwtUtils.ts` | JWT 解析、刷新调度 |
| `/src/bridge/codeSessionApi.ts` | Session API 调用 |
| `/src/bridge/remoteBridgeCore.ts` | 核心远程控制逻辑 |
| `/src/bridge/bridgeMessaging.ts` | 消息处理、control protocol |
| `/src/bridge/replBridgeTransport.ts` | 传输层实现 |
| `/src/bridge/trustedDevice.ts` | Trusted device token |
| `/src/bridge/envLessBridgeConfig.ts` | 配置参数 |