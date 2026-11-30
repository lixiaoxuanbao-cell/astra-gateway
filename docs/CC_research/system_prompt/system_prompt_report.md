---
title: 系统提示构建架构报告
source: docs/CC_research/system_prompt/system_prompt_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# 系统提示构建架构报告

## 一、系统提示组装架构

### 1.1 主入口

**文件**: `/src/constants/prompts.ts` - `getSystemPrompt()`

系统提示以 **字符串数组** 形式组装（branded type `SystemPrompt`），而非单个拼接字符串。此设计支持：

- **模块化段落管理** - 每段独立字符串
- **缓存控制粒度** - 不同段落获得不同 cache scopes
- **边界标记** - 静态与动态内容分离

```typescript
// SystemPrompt 是 branded type for readonly string arrays
export type SystemPrompt = readonly string[] & { readonly __brand: 'SystemPrompt' }
export function asSystemPrompt(value: readonly string[]): SystemPrompt
```

**关键文件**：
- `/src/constants/prompts.ts` - 主 `getSystemPrompt()`
- `/src/utils/systemPromptType.ts` - Branded type 定义
- `/src/utils/systemPrompt.ts` - `buildEffectiveSystemPrompt()`

## 二、工具描述集成

### 2.1 工具 Schema 生成

**文件**: `/src/utils/api.ts` - `toolToAPISchema()`

工具转换为 API schemas：

```typescript
export async function toolToAPISchema(tool: Tool, options): Promise<BetaToolUnion> {
  // Session-stable base schema cached to prevent mid-session flips
  const cacheKey = tool.inputJSONSchema
    ? `${tool.name}:${jsonStringify(tool.inputJSONSchema)}`
    : tool.name

  base = {
    name: tool.name,
    description: await tool.prompt({...}),  // Dynamic description generation
    input_schema: zodToJsonSchema(tool.inputSchema),
    strict: strictToolsEnabled && tool.strict === true,
    eager_input_streaming: fineGrainedToolStreamingEnabled,
  }

  // Per-request overlay: defer_loading, cache_control
  schema.defer_loading = options.deferLoading  // For tool search
  schema.cache_control = options.cacheControl  // For prompt caching
}
```

### 2.2 工具描述生成

每个工具有专门的 `prompt.ts` 文件（如 `/src/tools/BashTool/prompt.ts`）：
- 描述基于上下文**动态生成**（用户类型、权限、feature flags）
- 示例：BashTool 描述对外部用户包含 git commit 指令，对 ant 用户包含技能引用

## 三、上下文注入模式

### 3.1 用户上下文

**文件**: `/src/context.ts` - `getUserContext()`

Memoized async function 提供：
- `claudeMd` - CLAUDE.md 文件内容（项目指令）
- `currentDate` - 今日日期

```typescript
export const getUserContext = memoize(async () => {
  const claudeMd = shouldDisableClaudeMd
    ? null
    : getClaudeMds(filterInjectedMemoryFiles(await getMemoryFiles()))
  return {
    ...(claudeMd && { claudeMd }),
    currentDate: `Today's date is ${getLocalISODate()}.`,
  }
})
```

### 3.2 系统上下文

**文件**: `/src/context.ts` - `getSystemContext()`

Memoized async function 提供：
- `gitStatus` - Git 分支、状态、最近提交（截断到 2k chars）
- `cacheBreaker` - Optional injection for cache busting（ant-only）

```typescript
export const getSystemContext = memoize(async () => {
  const gitStatus = await getGitStatus()
  const injection = getSystemPromptInjection()  // Cache breaker
  return {
    ...(gitStatus && { gitStatus }),
    ...(injection && { cacheBreaker: `[CACHE_BREAKER: ${injection}]` }),
  }
})
```

## 四、Memory/State 包含

### 4.1 Memory 加载

**文件**: `/src/memdir/memdir.ts` - `loadMemoryPrompt()`

Auto-memory 系统：
- `MEMORY.md` 入口文件（最大 200 行，25KB）
- 超限时截断并警告
- Team memory paths 用于协作 memory

### 4.2 Session Memory

**文件**: `/src/services/SessionMemory/sessionMemory.ts`

Session memory 提取：
- 使用 `getSystemPrompt()` + `getUserContext()` + `getSystemContext()` 构建 cache-safe 参数
- Forks subagent 带隔离上下文用于 memory 提取

## 五、系统提示段落管理

### 5.1 段落缓存

**文件**: `/src/constants/systemPromptSections.ts`

两种段落类型：
1. **Cached sections** (`systemPromptSection`) - 计算一次，缓存直到 `/clear` 或 `/compact`
2. **Volatile sections** (`DANGEROUS_uncachedSystemPromptSection`) - 每轮重算（破坏缓存）

```typescript
export function systemPromptSection(name: string, compute: ComputeFn): SystemPromptSection {
  return { name, compute, cacheBreak: false }
}

export function DANGEROUS_uncachedSystemPromptSection(
  name: string,
  compute: ComputeFn,
  _reason: string
): SystemPromptSection {
  return { name, compute, cacheBreak: true }
}
```

## 六、Prompt Caching 策略

### 6.1 Cache Scope 分割

**文件**: `/src/utils/api.ts` - `splitSysPromptPrefix()`

边界标记 (`SYSTEM_PROMPT_DYNAMIC_BOUNDARY`) 分隔：
- **静态内容**（边界前）- `cacheScope: 'global'`（跨组织可缓存）
- **动态内容**（边界后）- `cacheScope: null`（无缓存）

```typescript
export function splitSysPromptPrefix(systemPrompt: SystemPrompt, options): SystemPromptBlock[] {
  // 3-4 blocks depending on mode:
  // 1. Attribution header (cacheScope: null)
  // 2. System prompt prefix (cacheScope: null or 'org')
  // 3. Static content before boundary (cacheScope: 'global')
  // 4. Dynamic content after boundary (cacheScope: null)
}
```

### 6.2 API Block 构建

```typescript
export function buildSystemPromptBlocks(
  systemPrompt: SystemPrompt,
  enablePromptCaching: boolean,
  options
): TextBlockParam[] {
  return splitSysPromptPrefix(systemPrompt, options).map(block => ({
    type: 'text',
    text: block.text,
    ...(enablePromptCaching && block.cacheScope && {
      cache_control: getCacheControl({ scope: block.cacheScope, querySource })
    }),
  }))
}
```

## 七、有效 Prompt 优先级链

**文件**: `/src/utils/systemPrompt.ts` - `buildEffectiveSystemPrompt()`

优先顺序：
1. **Override prompt** - 替换所有其他（loop mode）
2. **Coordinator prompt** - 如果 coordinator mode active
3. **Agent prompt** - 如果 mainThreadAgent set（proactive mode: APPENDED，normal: REPLACES）
4. **Custom prompt** - 通过 `--system-prompt`
5. **Default prompt** - 标准 Claude Code prompt
6. **Append prompt** - 总是在末尾添加（除非 override）

## 八、动态段落组装

```typescript
const dynamicSections = [
  systemPromptSection('session_guidance', () => getSessionSpecificGuidanceSection(...)),
  systemPromptSection('memory', () => loadMemoryPrompt()),
  systemPromptSection('ant_model_override', () => getAntModelOverrideSection()),
  systemPromptSection('env_info_simple', () => computeSimpleEnvInfo(...)),
  systemPromptSection('language', () => getLanguageSection(...)),
  systemPromptSection('output_style', () => getOutputStyleSection(...)),
  DANGEROUS_uncachedSystemPromptSection('mcp_instructions', () => getMcpInstructionsSection(...)),
  systemPromptSection('scratchpad', () => getScratchpadInstructions()),
  systemPromptSection('frc', () => getFunctionResultClearingSection(model)),
  // ...feature-flagged sections
]

const resolvedDynamicSections = await resolveSystemPromptSections(dynamicSections)

return [
  // Static cacheable content
  getSimpleIntroSection(),
  getSimpleSystemSection(),
  getSimpleDoingTasksSection(),
  getActionsSection(),
  getUsingYourToolsSection(),
  getSimpleToneAndStyleSection(),
  getOutputEfficiencySection(),
  // Boundary marker
  SYSTEM_PROMPT_DYNAMIC_BOUNDARY,
  // Dynamic resolved sections
  ...resolvedDynamicSections,
].filter(s => s !== null)
```

## 九、对 Astra Gateway 的启示

### 9.1 模式总结

| 模式 | 实现 |
|------|------|
| **模块化组装** | 字符串数组，branded type |
| **工具描述** | `toolToAPISchema()` 带 session-stable caching |
| **上下文注入** | Memoized `getUserContext()` + `getSystemContext()` |
| **Memory 加载** | 从 MEMORY.md `loadMemoryPrompt()` |
| **段落缓存** | `systemPromptSection()` + `resolveSystemPromptSections()` |
| **Cache scopes** | `splitSysPromptPrefix()` 带边界标记 |
| **优先级链** | `buildEffectiveSystemPrompt()` override hierarchy |

### 9.2 建议实现

```python
# astra_gateway 系统提示构建
from typing import list, Optional
from dataclasses import dataclass

@dataclass
class SystemPromptSection:
    name: str
    content: str
    cache_scope: Optional[str] = None  # 'global', 'org', None

SYSTEM_PROMPT_BOUNDARY = "---DYNAMIC_BOUNDARY---"

async def build_system_prompt(context: dict) -> list[str]:
    # Static sections (cacheable)
    static_sections = [
        get_intro_section(),
        get_system_section(),
        get_tools_section(await get_tool_descriptions()),
        # ... 其他静态段落
    ]

    # Dynamic sections (not cacheable)
    dynamic_sections = await resolve_sections([
        ('memory', load_memory_prompt()),
        ('env_info', get_env_info()),
        ('mcp_instructions', get_mcp_instructions()),
    ])

    return [
        *static_sections,
        SYSTEM_PROMPT_BOUNDARY,
        *dynamic_sections,
    ]

async def split_for_cache(prompt: list[str]) -> list[dict]:
    """Split prompt into cacheable blocks"""
    blocks = []
    found_boundary = False

    for section in prompt:
        if section == SYSTEM_PROMPT_BOUNDARY:
            found_boundary = True
            continue

        blocks.append({
            'type': 'text',
            'text': section,
            'cache_control': {'type': 'ephemeral'} if not found_boundary else None,
        })

    return blocks
```

## 十、核心文件清单

| 文件 | 职责 |
|------|------|
| `/src/constants/prompts.ts` | 主 `getSystemPrompt()` |
| `/src/utils/systemPromptType.ts` | Branded type |
| `/src/utils/systemPrompt.ts` | `buildEffectiveSystemPrompt()` |
| `/src/utils/api.ts` | `toolToAPISchema()` |
| `/src/context.ts` | `getUserContext()` / `getSystemContext()` |
| `/src/constants/systemPromptSections.ts` | 段落缓存机制 |
| `/src/memdir/memdir.ts` | Memory 加载 |