---
title: Agent 子代理系统架构报告
source: docs/CC_research/agent_system/agent_system_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# Agent 子代理系统架构报告

## 一、核心架构模式

### 1.1 Entry Point: buildTool() 模式

Agent 工具使用声明式工具定义模式，通过 lazy schemas 实现特性门控：

```typescript
// AgentTool.tsx
export const AgentTool = buildTool({
  name: AGENT_TOOL_NAME,
  aliases: [LEGACY_AGENT_TOOL_NAME],
  async prompt({ agents, tools, getToolPermissionContext, allowedAgentTypes }) {
    const toolPermissionContext = await getToolPermissionContext();
    // 按 MCP 要求和权限规则过滤 Agent
    const filteredAgents = filterDeniedAgents(
      filterAgentsByMcpRequirements(agents, mcpServersWithTools),
      toolPermissionContext,
      AGENT_TOOL_NAME
    );
    return await getPrompt(filteredAgents, isCoordinator, allowedAgentTypes);
  },
  get inputSchema(): InputSchema { return inputSchema(); },
  get outputSchema(): OutputSchema { return outputSchema(); },
  async call(input, context, ...) { /* 执行逻辑 */ }
});
```

### 1.2 Lazy Schema 模式

Schemas 使用 `lazySchema()` 根据 feature flags 条件暴露参数：

```typescript
const inputSchema = lazySchema(() => {
  const schema = feature('KAIROS')
    ? fullInputSchema()
    : fullInputSchema().omit({ cwd: true });

  return isBackgroundTasksDisabled || isForkSubagentEnabled()
    ? schema.omit({ run_in_background: true })
    : schema;
});
```

## 二、Fork vs Inline 执行模式

### 2.1 Fork 模式（上下文继承）

Fork 子代理继承父代理的完整对话上下文，实现 prompt cache 共享：

```typescript
// forkSubagent.ts
export function buildForkedMessages(
  directive: string,
  assistantMessage: AssistantMessage,
): MessageType[] {
  // 克隆 assistant 消息，包含所有 tool_use blocks
  const fullAssistantMessage = { ...assistantMessage, uuid: randomUUID() };

  // 构建占位符 tool_results 用于缓存相同的 prefixes
  const toolResultBlocks = toolUseBlocks.map(block => ({
    type: 'tool_result',
    tool_use_id: block.id,
    content: [{ type: 'text', text: FORK_PLACEHOLDER_RESULT }]
  }));

  // 结果: [...history, assistant(all_tool_uses), user(placeholder_results..., directive)]
  return [fullAssistantMessage, toolResultMessage];
}
```

### 2.2 Fork Agent 定义

Fork 使用合成 Agent，具有特殊属性：

```typescript
export const FORK_AGENT = {
  agentType: FORK_SUBAGENT_TYPE,
  tools: ['*'],
  maxTurns: 200,
  model: 'inherit',          // 保持父代理的模型
  permissionMode: 'bubble',  // 将提示浮出到父终端
  useExactTools: true,       // 获取父代理的精确工具池
  getSystemPrompt: () => '', // 使用父代理已渲染的 prompt
} satisfies BuiltInAgentDefinition;
```

### 2.3 递归 Fork 防护

通过样板标签检测防止嵌套 fork：

```typescript
export function isInForkChild(messages: MessageType[]): boolean {
  return messages.some(m => {
    if (m.type !== 'user') return false;
    return content.some(block =>
      block.type === 'text' &&
      block.text.includes(`<${FORK_BOILERPLATE_TAG}>`)
    );
  });
}
```

## 三、Agent 定义类型

### 3.1 三层 Agent 类型系统

```typescript
export type AgentDefinition =
  | BuiltInAgentDefinition   // 动态 prompts, source: 'built-in'
  | CustomAgentDefinition    // 用户/项目/策略设置
  | PluginAgentDefinition    // 插件元数据附加

type BaseAgentDefinition = {
  agentType: string
  whenToUse: string
  tools?: string[]           // 白名单
  disallowedTools?: string[] // 黑名单
  mcpServers?: AgentMcpServerSpec[]
  hooks?: HooksSettings
  model?: string
  permissionMode?: PermissionMode
  maxTurns?: number
  omitClaudeMd?: boolean     // 只读 Agent 跳过 CLAUDE.md
  memory?: AgentMemoryScope
  isolation?: 'worktree' | 'remote'
};
```

### 3.2 内置 Agent 示例（Explore）

```typescript
export const EXPLORE_AGENT: BuiltInAgentDefinition = {
  agentType: 'Explore',
  whenToUse: 'Fast agent specialized for exploring codebases...',
  disallowedTools: [
    AGENT_TOOL_NAME,
    FILE_EDIT_TOOL_NAME,
    FILE_WRITE_TOOL_NAME,
  ],
  source: 'built-in',
  model: process.env.USER_TYPE === 'ant' ? 'inherit' : 'haiku',
  omitClaudeMd: true,  // 每周节省 ~5-15 Gtok
  getSystemPrompt: () => getExploreSystemPrompt(),
};
```

## 四、Agent 生命周期管理

### 4.1 执行流程

```
AgentTool.call()
  → resolve agent definition
  → assemble worker tool pool
  → create worktree if isolation
  → runAgent()
  → query() generator
```

### 4.2 权限模式继承

```typescript
const agentGetAppState = () => {
  let toolPermissionContext = state.toolPermissionContext;

  // 除非父代理是 bypassPermissions/acceptEdits，覆盖权限模式
  if (agentPermissionMode &&
      state.toolPermissionContext.mode !== 'bypassPermissions' &&
      state.toolPermissionContext.mode !== 'acceptEdits') {
    toolPermissionContext = { ...toolPermissionContext, mode: agentPermissionMode };
  }

  // 异步 Agent 避免提示（bubble 模式除外）
  const shouldAvoidPrompts = agentPermissionMode === 'bubble'
    ? false
    : isAsync;

  return { ...state, toolPermissionContext, effortValue };
};
```

### 4.3 MCP Server 初始化

Agent 可以定义附加 MCP servers：

```typescript
async function initializeAgentMcpServers(
  agentDefinition: AgentDefinition,
  parentClients: MCPServerConnection[],
): Promise<{ clients, tools, cleanup }> {
  if (!agentDefinition.mcpServers?.length) {
    return { clients: parentClients, tools: [], cleanup: async () => {} };
  }

  // 连接到 Agent 特定的 servers
  for (const spec of agentDefinition.mcpServers) {
    const client = await connectToServer(name, config);
    agentClients.push(client);
    if (isNewlyCreated) newlyCreatedClients.push(client);
  }

  // 仅清理 Agent 创建的 clients（非共享/引用）
  const cleanup = async () => {
    for (const client of newlyCreatedClients) {
      if (client.type === 'connected') await client.cleanup();
    }
  };

  return { clients: [...parentClients, ...agentClients], tools: agentTools, cleanup };
}
```

## 五、工具解析模式

### 5.1 Wildcard + Allowlist/Denylist 解析

```typescript
export function resolveAgentTools(
  agentDefinition: Pick<AgentDefinition, 'tools' | 'disallowedTools' | 'source' | 'permissionMode'>,
  availableTools: Tools,
  isAsync = false,
): ResolvedAgentTools {
  const hasWildcard = agentTools === undefined ||
    (agentTools.length === 1 && agentTools[0] === '*');

  if (hasWildcard) {
    return {
      hasWildcard: true,
      validTools: [],
      invalidTools: [],
      resolvedTools: allowedAvailableTools,
    };
  }

  // 特殊情况: Agent(worker,researcher) 携带 allowedAgentTypes
  if (toolName === AGENT_TOOL_NAME && ruleContent) {
    allowedAgentTypes = ruleContent.split(',').map(s => s.trim());
  }

  return { hasWildcard, validTools, invalidTools, resolvedTools, allowedAgentTypes };
}
```

## 六、输出 Schema Union 类型

### 6.1 多状态输出模式

```typescript
export const outputSchema = lazySchema(() => {
  const syncOutputSchema = agentToolResultSchema().extend({
    status: z.literal('completed'),
    prompt: z.string()
  });
  const asyncOutputSchema = z.object({
    status: z.literal('async_launched'),
    agentId: z.string(),
    outputFile: z.string(),
  });
  return z.union([syncOutputSchema, asyncOutputSchema]);
});

// 内部类型（从导出 schema 排除，用于死代码消除）
type TeammateSpawnedOutput = {
  status: 'teammate_spawned';
  teammate_id: string;
  tmux_session_name: string;
};
type RemoteLaunchedOutput = {
  status: 'remote_launched';
  taskId: string;
  sessionUrl: string;
};
```

## 七、核心文件清单

| 文件 | 职责 |
|------|------|
| `/src/tools/AgentTool/AgentTool.tsx` | 入口点、schemas、Agent 选择 |
| `/src/tools/AgentTool/runAgent.ts` | 执行 generator、上下文设置 |
| `/src/tools/AgentTool/forkSubagent.ts` | Fork 模式实现 |
| `/src/tools/AgentTool/loadAgentsDir.ts` | Agent 定义类型、加载 |
| `/src/tools/AgentTool/builtInAgents.ts` | 内置 Agent 注册 |
| `/src/tools/AgentTool/agentToolUtils.ts` | 工具过滤、解析 |
| `/src/tools/AgentTool/prompt.ts` | 动态 prompt 生成 |
| `/src/tools/AgentTool/resumeAgent.ts` | Agent resume 逻辑 |
| `/src/tools/AgentTool/constants.ts` | 工具名、one-shot 类型 |

## 八、对 Astra Gateway 的启示

### 8.1 可借鉴的设计模式

| CC_repo 模式 | Astra Gateway 应用 |
|-------------|-------------------|
| lazySchema for Feature Gates | 消费者适配器可根据配置动态暴露参数 |
| Fork Boilerplate Pattern | 子任务注入结构化 XML 标签，防止递归 |
| Placeholder Results for Cache Sharing | 子代理使用相同占位符，最大化缓存命中 |
| omitClaudeMd for Read-Only Agents | 只读处理器跳过完整上下文加载 |
| Tool Pool Assembly Before runAgent() | 预组装工具池避免循环依赖 |

### 8.2 建议实现

```python
# astra_gateway Agent/处理器模式
from dataclasses import dataclass
from typing import Callable, Awaitable, Optional

@dataclass(frozen=True)
class ProcessorDefinition:
    processor_type: str
    when_to_use: str
    tools: Optional[list[str]] = None      # 白名单
    disallowed_tools: Optional[list[str]] = None  # 黑名单
    model: Optional[str] = None
    permission_mode: str = 'default'
    max_turns: int = 100
    omit_context: bool = False  # 跳过完整上下文
    isolation: Optional[str] = None  # 'worktree' / 'remote'

class ProcessorRegistry:
    _processors: dict[str, ProcessorDefinition] = {}

    @classmethod
    def register(cls, definition: ProcessorDefinition):
        cls._processors[definition.processor_type] = definition

    @classmethod
    def resolve_tools(cls, definition: ProcessorDefinition, available_tools: list) -> list:
        if definition.tools == ['*']:
            return [t for t in available_tools if t.name not in (definition.disallowed_tools or [])]
        return [t for t in available_tools if t.name in (definition.tools or [])]
```