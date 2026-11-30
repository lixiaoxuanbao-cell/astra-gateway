---
title: API 服务架构报告
source: docs/CC_research/api_service/api_service_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# API 服务架构报告

## 一、Anthropic API 客户端实现

### 1.1 多提供商客户端创建

**文件**: `/src/services/api/client.ts`

```typescript
async function getAnthropicClient({
  apiKey,
  maxRetries,
  model,
  fetchOverride,
  source,
}): Promise<Anthropic> {
  // Default headers with session tracking
  const defaultHeaders = {
    'x-app': 'cli',
    'User-Agent': getUserAgent(),
    'X-Claude-Code-Session-Id': getSessionId(),
    ...customHeaders,
  }

  // Provider-specific client instantiation
  if (isEnvTruthy(process.env.CLAUDE_CODE_USE_BEDROCK)) {
    return new AnthropicBedrock(bedrockArgs)
  }
  if (isEnvTruthy(process.env.CLAUDE_CODE_USE_FOUNDRY)) {
    return new AnthropicFoundry(foundryArgs)
  }
  if (isEnvTruthy(process.env.CLAUDE_CODE_USE_VERTEX)) {
    return new AnthropicVertex(vertexArgs)
  }

  // Default: first-party Anthropic API
  return new Anthropic(clientConfig)
}
```

### 1.2 认证流程

- OAuth token check and refresh before client creation
- API key fallback for non-subscribers
- Bearer token injection via Authorization header
- Custom headers support via `ANTHROPIC_CUSTOM_HEADERS` env var

## 二、流式响应处理

### 2.1 Raw Stream 处理

**文件**: `/src/services/api/claude.ts`

```typescript
// 避免 O(n^2) partial JSON parsing
const result = await anthropic.beta.messages
  .create({ ...params, stream: true }, { signal })
  .withResponse()

streamRequestId = result.request_id
streamResponse = result.response
stream = result.data

// Stream event handling with state accumulation
for await (const part of stream) {
  switch (part.type) {
    case 'message_start':
      partialMessage = part.message
      usage = updateUsage(usage, part.message?.usage)
      break

    case 'content_block_start':
      contentBlocks[part.index] = { ...part.content_block }
      break

    case 'content_block_delta':
      // Incremental content accumulation
      if (delta.type === 'text_delta') {
        contentBlock.text += delta.text
      } else if (delta.type === 'input_json_delta') {
        contentBlock.input += delta.partial_json
      }
      break

    case 'content_block_stop':
      // Yield completed message block
      yield { type: 'assistant', message: { ...partialMessage, content: [contentBlock] } }
      break

    case 'message_delta':
      usage = updateUsage(usage, part.usage)
      stopReason = part.delta.stop_reason
      break
  }
}
```

### 2.2 流式保障机制

- **Idle timeout watchdog**: 90s 无 chunks 则中止（可配置）
- **Stall detection**: >30s gaps 间警告日志
- **Incomplete stream detection**: 无 events 时回退到非流式
- **Resource cleanup**: 显式 `body.cancel()` 释放 native TLS buffers

## 三、错误处理模式

### 3.1 错误分类

**文件**: `/src/services/api/errors.ts`

```typescript
function getAssistantMessageFromError(error: unknown, model: string): AssistantMessage {
  // 1. Timeout errors
  if (error instanceof APIConnectionTimeoutError) {
    return createAssistantAPIErrorMessage({ content: API_TIMEOUT_ERROR_MESSAGE })
  }

  // 2. Rate limit errors (429) - extract quota headers
  if (error instanceof APIError && error.status === 429) {
    const rateLimitType = error.headers?.get('anthropic-ratelimit-unified-representative-claim')
    return createAssistantAPIErrorMessage({ content: specificErrorMessage, error: 'rate_limit' })
  }

  // 3. Prompt too long errors
  if (error.message.toLowerCase().includes('prompt is too long')) {
    return createAssistantAPIErrorMessage({ content: PROMPT_TOO_LONG_ERROR_MESSAGE, errorDetails: error.message })
  }

  // 4. Authentication errors (401/403)
  if (error.status === 401 || error.status === 403) {
    return createAssistantAPIErrorMessage({ content: 'Please run /login', error: 'authentication_failed' })
  }

  // 5. Connection errors (SSL, network)
  if (error instanceof APIConnectionError) {
    return createAssistantAPIErrorMessage({ content: formatAPIError(error) })
  }
}
```

### 3.2 处理的错误类型

- `APIConnectionTimeoutError` / `APIConnectionError` - Network/timeout
- `APIError` with status codes (400, 401, 403, 404, 429, 500+, 529)
- Image/PDF size errors, tool_use mismatches, credit balance issues

## 四、重试逻辑

### 4.1 Exponential Backoff

**文件**: `/src/services/api/withRetry.ts`

```typescript
async function* withRetry<T>(
  getClient: () => Promise<Anthropic>,
  operation: (client, attempt, context) => Promise<T>,
  options: RetryOptions,
): AsyncGenerator<SystemAPIErrorMessage, T> {

  for (let attempt = 1; attempt <= maxRetries + 1; attempt++) {
    try {
      // Re-authenticate on 401/403
      if (client === null || isAuthError(lastError)) {
        await handleOAuth401Error(failedAccessToken)
        client = await getClient()
      }
      return await operation(client, attempt, retryContext)

    } catch (error) {
      // Check if retryable
      if (!shouldRetry(error)) {
        throw new CannotRetryError(error, retryContext)
      }

      // Calculate delay with exponential backoff + jitter
      const delayMs = getRetryDelay(attempt, retryAfterHeader)
      // baseDelay * 2^(attempt-1) + random jitter

      yield createSystemAPIErrorMessage(error, delayMs, attempt, maxRetries)
      await sleep(delayMs, signal)
    }
  }
}
```

### 4.2 重试决策逻辑

```typescript
function shouldRetry(error: APIError): boolean {
  // Check x-should-retry header
  const shouldRetryHeader = error.headers?.get('x-should-retry')
  if (shouldRetryHeader === 'true' && (!isSubscriber || isEnterprise())) return true
  if (shouldRetryHeader === 'false' && !(isAnt && is5xx)) return false

  // Status code based decisions
  if (error.status === 408) return true  // Request timeout
  if (error.status === 409) return true  // Lock timeout
  if (error.status === 429) return !isSubscriber || isEnterprise()
  if (error.status === 401) { clearApiKeyCache(); return true }
  if (error.status >= 500) return true

  return error instanceof APIConnectionError
}
```

### 4.3 特殊重试模式

- **Persistent retry**: 无人值守 session（无限 429/529 retry）
- **Fast mode cooldown**: 429 时切换到标准速度 model
- **Model fallback**: 重复 529（Opus -> Sonnet）
- **Non-streaming fallback**: 流式失败时回退

## 五、消息构建

### 5.1 Message Param 构建

```typescript
function userMessageToMessageParam(message: UserMessage, addCache = false): MessageParam {
  if (addCache && typeof message.message.content === 'string') {
    return {
      role: 'user',
      content: [{
        type: 'text',
        text: message.message.content,
        cache_control: { type: 'ephemeral', ttl: '1h' }
      }]
    }
  }
  return { role: 'user', content: [...message.message.content] }
}
```

### 5.2 Request 构建

```typescript
const params = {
  model: normalizeModelStringForAPI(options.model),
  messages: addCacheBreakpoints(messagesForAPI, enablePromptCaching),
  system: buildSystemPromptBlocks(systemPrompt, enablePromptCaching),
  tools: allTools,
  tool_choice: options.toolChoice,
  betas: betasParams,
  metadata: getAPIMetadata(),
  max_tokens: maxOutputTokens,
  thinking: { type: 'adaptive' } | { type: 'enabled', budget_tokens: N },
  temperature: hasThinking ? undefined : 1,
  output_config: { effort: 'high' | 'medium' | 'low' },
  speed: isFastMode ? 'fast' : undefined,
}
```

### 5.3 Cache Control 策略

- Ephemeral cache on last content block of messages
- 1h TTL for eligible users
- Global cache scope for system prompts（无 MCP tools 时）
- Cache editing beta for microcompact

## 六、对 Astra Gateway 的启示

### 6.1 多提供商客户端模式

```python
# astra_gateway API 客户端
from anthropic import Anthropic, AnthropicBedrock, AnthropicVertex

async def get_client(config: dict) -> Anthropic:
    headers = {
        'x-app': 'astra-gateway',
        'User-Agent': get_user_agent(),
        'X-Astra-Session-Id': get_session_id(),
    }

    if config.get('use_bedrock'):
        return AnthropicBedrock(
            aws_access_key=config['aws_key'],
            aws_secret_key=config['aws_secret'],
            **headers
        )

    if config.get('use_vertex'):
        return AnthropicVertex(
            project_id=config['gcp_project'],
            region=config['gcp_region'],
            **headers
        )

    return Anthropic(
        api_key=config['api_key'],
        default_headers=headers
    )
```

### 6.2 流式处理模式

```python
# astra_gateway 流式处理
async def stream_response(client, params: dict):
    partial_message = None
    content_blocks = {}
    usage = {}

    with client.messages.stream(**params) as stream:
        for event in stream:
            if event.type == 'message_start':
                partial_message = event.message
                usage = event.message.usage

            elif event.type == 'content_block_start':
                content_blocks[event.index] = event.content_block

            elif event.type == 'content_block_delta':
                block = content_blocks[event.index]
                if event.delta.type == 'text_delta':
                    block.text += event.delta.text
                    yield {'type': 'text_delta', 'text': event.delta.text}

            elif event.type == 'message_delta':
                usage = event.usage
                stop_reason = event.delta.stop_reason

    return {'message': partial_message, 'usage': usage}
```

### 6.3 重试模式

```python
# astra_gateway 重试逻辑
import asyncio
from functools import wraps

RETRYABLE_STATUS_CODES = {408, 409, 429, 500, 502, 503, 504}

async def with_retry(
    operation,
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
):
    for attempt in range(max_retries + 1):
        try:
            return await operation()
        except APIError as e:
            if e.status_code not in RETRYABLE_STATUS_CODES:
                raise

            if attempt == max_retries:
                raise

            # Exponential backoff with jitter
            delay = min(base_delay * (2 ** attempt), max_delay)
            delay += random.uniform(0, delay * 0.1)  # 10% jitter

            yield {'type': 'retry', 'attempt': attempt + 1, 'delay': delay}
            await asyncio.sleep(delay)
```

### 6.4 错误处理模式

```python
# astra_gateway 错误处理
from dataclasses import dataclass

@dataclass
class APIErrorMessage:
    content: str
    error_type: Optional[str] = None
    error_details: Optional[str] = None

def handle_api_error(error: Exception) -> APIErrorMessage:
    if isinstance(error, APIConnectionTimeoutError):
        return APIErrorMessage(
            content="Request timed out. Please try again.",
            error_type="timeout"
        )

    if isinstance(error, APIError):
        if error.status_code == 429:
            return APIErrorMessage(
                content="Rate limit exceeded. Waiting before retry...",
                error_type="rate_limit"
            )

        if error.status_code in (401, 403):
            return APIErrorMessage(
                content="Authentication failed. Please check credentials.",
                error_type="auth_failed"
            )

        if error.status_code >= 500:
            return APIErrorMessage(
                content="Server error. Retrying...",
                error_type="server_error"
            )

    return APIErrorMessage(
        content=f"Unexpected error: {str(error)}",
        error_type="unknown"
    )
```

## 七、核心文件清单

| 文件 | 职责 |
|------|------|
| `/src/services/api/client.ts` | 客户端创建、认证 |
| `/src/services/api/claude.ts` | 主流式/query 实现 |
| `/src/services/api/withRetry.ts` | 重试逻辑带 backoff |
| `/src/services/api/errors.ts` | 错误分类和消息 |
| `/src/services/api/errorUtils.ts` | 连接/SSL 错误处理 |
| `/src/services/api/logging.ts` | API telemetry 和日志 |
| `/src/services/api/grove.ts` | OAuth API 模式 |
| `/src/services/api/bootstrap.ts` | Bootstrap 数据获取 |