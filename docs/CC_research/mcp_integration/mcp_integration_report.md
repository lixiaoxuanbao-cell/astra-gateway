---
title: MCP 工具集成架构报告
source: docs/CC_research/mcp_integration/mcp_integration_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# MCP 工具集成架构报告

## 一、核心架构概览

MCP (Model Context Protocol) 集成位于 `/src/services/mcp/`，包含以下关键文件：

| 文件 | 职责 | 大小 |
|------|------|------|
| `client.ts` | MCP 客户端核心、连接管理、工具发现 | 119KB |
| `config.ts` | 配置解析、server 去重、策略检查 | 51KB |
| `auth.ts` | OAuth 认证、token 管理、XAA 支持 | 89KB |
| `types.ts` | 类型定义和 Zod schemas | 7KB |
| `useManageMCPConnections.ts` | React hook 用于连接生命周期 | 45KB |
| `headersHelper.ts` | MCP servers 动态 header 注入 | 5KB |
| `elicitationHandler.ts` | Server 到用户交互处理 | 10KB |

## 二、传输类型

```typescript
export const TransportSchema = z.enum(['stdio', 'sse', 'sse-ide', 'http', 'ws', 'sdk'])
```

支持的传输：
- **stdio**: 通过 `StdioClientTransport` 的本地子进程
- **sse**: 通过 `SSEClientTransport` 的 Server-Sent Events
- **sse-ide**: IDE 特定的 SSE 传输
- **http**: 通过 `StreamableHTTPClientTransport` 的可流式 HTTP
- **ws**: 自定义 `WebSocketTransport` 的 WebSocket
- **sdk**: 进程内 SDK servers

## 三、MCP 客户端核心

### 3.1 连接管理

```typescript
export const connectToServer = memoize(
  async (name: string, serverRef: ScopedMcpServerConfig, serverStats?): Promise<MCPServerConnection> => {
    // 根据 config.type 选择传输
    // 1. SSE: SSEClientTransport with authProvider
    // 2. HTTP: StreamableHTTPClientTransport with authProvider
    // 3. WebSocket: Custom WebSocketTransport
    // 4. stdio: StdioClientTransport
    // 5. claudeai-proxy: StreamableHTTPClientTransport via proxy
  },
  getServerCacheKey,
)
```

**连接状态**：
```typescript
type MCPServerConnection =
  | ConnectedMCPServer    // { type: 'connected', client, capabilities, ... }
  | FailedMCPServer       // { type: 'failed', error }
  | NeedsAuthMCPServer    // { type: 'needs-auth' }
  | PendingMCPServer      // { type: 'pending', reconnectAttempt }
  | DisabledMCPServer     // { type: 'disabled' }
```

### 3.2 工具发现机制

```typescript
export const fetchToolsForClient = memoizeWithLRU(
  async (client: MCPServerConnection): Promise<Tool[]> => {
    if (client.type !== 'connected') return []

    // 1. 检查 capabilities.tools
    // 2. 通过 JSON-RPC 请求 tools/list
    // 3. 转换为内部 Tool 格式
    // 4. 应用名称规范化 (mcp__<server>__<tool>)
    // 5. 添加 MCPTool 行为（call, permissions, 等）
  },
  (client) => client.name,
  MCP_FETCH_CACHE_SIZE, // 20
)
```

**工具命名模式**：
```typescript
const fullyQualifiedName = buildMcpToolName(client.name, tool.name)
// 示例: mcp__slack__send_message
```

### 3.3 HTTP/WebSocket 传输模式

**HTTP 传输设置**：
```typescript
const transportOptions: StreamableHTTPClientTransportOptions = {
  authProvider,
  fetch: wrapFetchWithTimeout(
    wrapFetchWithStepUpDetection(createFetchWithInit(), authProvider),
  ),
  requestInit: {
    headers: {
      'User-Agent': getMCPUserAgent(),
      Authorization: `Bearer ${sessionIngressToken}`,
      ...combinedHeaders,
    },
  },
}
transport = new StreamableHTTPClientTransport(new URL(serverRef.url), transportOptions)
```

**WebSocket 传输**：
```typescript
export class WebSocketTransport implements Transport {
  private ws: WebSocketLike

  async send(message: JSONRPCMessage): Promise<void> {
    this.ws.send(jsonStringify(message))
  }
  // 同时支持 Bun native WebSocket 和 Node ws package
}
```

## 四、配置系统

### 4.1 配置范围

```typescript
export const ConfigScopeSchema = z.enum([
  'local',      // 本地 .mcp.json
  'user',       // 用户级设置
  'project',    // 项目级设置
  'dynamic',    // 动态/运行时配置
  'enterprise', // 企业托管配置
  'claudeai',   // Claude.ai connectors
  'managed',    // 托管设置
])
```

### 4.2 Server 去重

```typescript
export function getMcpServerSignature(config: McpServerConfig): string | null {
  const cmd = getServerCommandArray(config)
  if (cmd) return `stdio:${jsonStringify(cmd)}`

  const url = getServerUrl(config)
  if (url) return `url:${unwrapCcrProxyUrl(url)}`

  return null
}
```

**去重逻辑**：
- Plugin servers 与 manual servers 去重
- Claude.ai connectors 与启用的 manual servers 去重
- 首次加载获胜

### 4.3 策略过滤

```typescript
function isMcpServerAllowedByPolicy(serverName: string, config?: McpServerConfig): boolean {
  // 1. Denylist 优先
  // 2. 检查 allowedMcpServers（名称、命令、URL 模式）
  // 3. 支持通配符 URL 匹配
}
```

## 五、OAuth 认证

### 5.1 ClaudeAuthProvider 类

实现 MCP SDK 的 `OAuthClientProvider`：

```typescript
export class ClaudeAuthProvider implements OAuthClientProvider {
  async state(): Promise<string>
  async clientInformation(): Promise<OAuthClientInformation | undefined>
  async saveClientInformation(client: OAuthClientInformationFull): Promise<void>
  async tokens(): Promise<OAuthTokens | undefined>
  async saveTokens(tokens: OAuthTokens): Promise<void>

  get clientMetadata(): OAuthClientMetadata {
    return {
      client_name: `Claude Code (${this.serverName})`,
      redirect_uris: [this.redirectUri],
      grant_types: ['authorization_code', 'refresh_token'],
      response_types: ['code'],
      token_endpoint_auth_method: 'none', // Public client
    }
  }
}
```

### 5.2 OAuth 流程

**发现顺序** (RFC 9728 → RFC 8414)：
1. 在 MCP server 探测 `/.well-known/oauth-protected-resource`
2. 读取 `authorization_servers[0]`，然后对该 URL 执行 RFC 8414
3. 回退：直接对 MCP server URL 执行 RFC 8414

**Token 存储**：
```typescript
export function getServerKey(serverName: string, serverConfig): string {
  const configJson = jsonStringify({ type, url, headers })
  const hash = createHash('sha256').update(configJson).digest('hex').substring(0, 16)
  return `${serverName}|${hash}`
}
```

### 5.3 XAA (Cross-App Access)

通过缓存 id_token 静默重新认证：
```typescript
async function performMCPXaaAuth(serverName, serverConfig, onAuthorizationUrl, abortSignal) {
  // 1. 从 IdP 获取 id_token（缓存或通过 OIDC 流程）
  // 2. 运行 RFC 8693 + RFC 7523 交换
  // 3. 将 tokens 保存到与正常 OAuth 相同的 keychain slot
}
```

## 六、对 Astra Gateway 的启示

### 6.1 连接管理模式

```python
# 记忆化连接，带 cache key
connect_to_server = memoize(
    async def _(name, config):
        # ... 连接逻辑
    ,
    lambda name, config: f"{name}-{json_stringify(config)}",
)

# 关闭时清除缓存
client.onclose = lambda: (
    connect_to_server.cache.delete(key),
    fetch_tools_for_client.cache.delete(name),
)
```

### 6.2 工具发现模式

```python
# 1. 通过 JSON-RPC 列出工具
result = await client.request(
    {'method': 'tools/list'},
    ListToolsResultSchema,
)

# 2. 转换为内部格式，带 server 前缀
return [{
    'name': f"mcp__{server_name}__{tool.name}",
    'mcp_info': {'server_name': server_name, 'tool_name': tool.name},
    # ... 工具实现
} for tool in result.tools]
```

### 6.3 动态 Headers 模式

```python
async def get_mcp_server_headers(server_name, config) -> dict:
    static_headers = config.headers or {}
    dynamic_headers = await get_mcp_headers_from_helper(server_name, config) or {}
    return {**static_headers, **dynamic_headers}
```

### 6.4 Elicitation 模式

```python
# 通过回调实现 server 到用户交互
client.set_request_handler(ElicitRequestSchema, async (request, extra):
    # 1. 运行 hooks 获取程序化响应
    # 2. 为用户交互排队 UI 事件
    # 3. 返回用户响应
)
```

## 七、建议集成方案

1. **传输层**：使用 `StreamableHTTPClientTransport` 用于 HTTP-based MCP servers，带自定义 `authProvider`

2. **连接管理**：
   - 使用记忆化连接，cache key 基于 server name + config hash
   - 实现连接状态机（pending -> connected/failed/needs-auth）

3. **工具发现**：
   - 连接后调用 `tools/list`
   - 用 `mcp__<server>__` namespace 前缀工具
   - 每个 server 带 LRU 淘汰的缓存

4. **认证**：
   - 实现 `OAuthClientProvider` 接口
   - 将 tokens 存储在安全存储，带 server key hash
   - 同时支持 DCR 和预配置 client credentials

5. **配置**：
   - 从 JSON 解析，带 Zod 验证
   - 支持多范围（user/project/enterprise）
   - 按 signature 实现 server 去重

## 八、核心文件路径

| 文件路径 | 职责 |
|----------|------|
| `/src/services/mcp/client.ts` | MCP 客户端核心 |
| `/src/services/mcp/config.ts` | 配置解析 |
| `/src/services/mcp/auth.ts` | OAuth 认证 |
| `/src/services/mcp/types.ts` | 类型定义 |
| `/src/utils/mcpWebSocketTransport.ts` | WebSocket 传输 |
| `/src/services/mcp/headersHelper.ts` | 动态 headers |
| `/src/services/mcp/elicitationHandler.ts` | 用户交互 |