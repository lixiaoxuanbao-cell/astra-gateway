---
title: 工具系统架构报告
source: docs/CC_research/tools_system/tools_system_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# 工具系统架构报告

## 一、Tool 类型架构

### 1.1 buildTool 工厂函数

**文件**: `/src/Tool.ts`

使用 `buildTool` 工厂函数，提供安全默认值：

```typescript
export function buildTool<T extends ToolDefinition>(definition: T): Tool {
  return {
    name: definition.name,
    aliases: definition.aliases || [],
    description: definition.description || '',
    prompt: definition.prompt || defaultPrompt,
    inputSchema: definition.inputSchema || defaultInputSchema,
    outputSchema: definition.outputSchema,
    call: definition.call,
    checkPermissions: definition.checkPermissions || defaultCheckPermissions,
    mapToolResultToToolResultBlockParam: definition.mapToolResultToToolResultBlockParam || defaultMapper,
    // ... other defaults
  }
}
```

### 1.2 核心方法链

```
validateInput → checkPermissions → call → mapToolResultToToolResultBlockParam
```

- `validateInput`: Zod schema 验证输入
- `checkPermissions`: 检查权限规则
- `call`: 执行工具逻辑
- `mapToolResultToToolResultBlockParam`: 将结果转换为 API 格式

### 1.3 Lazy Schema 模式

通过 `lazySchema` 延迟构造避免循环依赖：

```typescript
// 避免在模块加载时立即构造 schema
get inputSchema(): InputSchema {
  return inputSchema()  // 延迟调用
}
```

## 二、权限系统设计

### 2.1 ToolPermissionContext

```typescript
type ToolPermissionContext = {
  mode: PermissionMode
  alwaysAllowRules: ToolPermissionRulesBySource
  alwaysDenyRules: ToolPermissionRulesBySource
  alwaysAskRules: ToolPermissionRulesBySource
  // ... 其他字段
}
```

### 2.2 PermissionResult

支持四种行为：

```typescript
type PermissionResult = {
  behavior: 'allow' | 'deny' | 'ask' | 'passthrough'
  message?: string
  updatedInput?: unknown
}
```

### 2.3 Hook 模式匹配

每个工具可自定义 `preparePermissionMatcher`：

```typescript
// BashTool 的 hook 模式匹配
preparePermissionMatcher: (input) => {
  // 解析命令，提取工具名和参数
  const { toolName, ruleContent } = parseBashCommand(input.command)
  return { toolName, ruleContent }
}
```

## 三、工具组织结构

### 3.1 按功能域分目录

```
src/tools/
├── BashTool/           # Shell 执行（2600+ 行最复杂）
│   ├── BashTool.ts     # 主文件
│   ├── prompt.ts       # 描述生成
│   ├── UI.tsx          # 终端 UI
│   └── constants.ts    # 命令名
├── FileReadTool/       # 文件读取
├── FileWriteTool/      # 文件写入
├── FileEditTool/       # 文件编辑
├── GlobTool/           # 文件搜索
├── GrepTool/           # 内容搜索
├── AgentTool/          # 子代理系统
├── MCPTool/            # MCP 工具调用
├── TaskCreateTool/     # 任务创建
├── TaskStopTool/       # 任务停止
├── shared/             # 共享工具
│   ├── gitOperationTracking.ts
│   └── spawnMultiAgent.ts
└── ... (50+ more)
```

### 3.2 每个工具目录组成

| 文件 | 职责 |
|------|------|
| `*.ts` | 主实现（call, schemas） |
| `prompt.ts` | 动态描述生成 |
| `UI.tsx` | Ink React 终端 UI |
| `constants.ts` | 工具名、常量 |

## 四、BashTool 安全机制

### 4.1 多层检查架构

**文件**: `/src/tools/BashTool/BashTool.ts` (2600+ 行)

```
语义分析 → 路径约束 → 规则匹配 → 分类器
```

### 4.2 Tree-sitter AST 解析

检测命令注入：

```typescript
// 使用 tree-sitter 解析 shell 命令 AST
const tree = parser.parse(input.command)

// 检测危险模式
for (const node of tree.rootNode.children) {
  if (node.type === 'command_substitution') {
    // $(...) 或 `...` - 检测嵌套命令
    checkNestedCommand(node)
  }
  if (node.type === 'variable_expansion') {
    // $VAR - 检测变量展开
    checkVariableExpansion(node)
  }
}
```

### 4.3 Prefix/Wildcard 规则

```typescript
// 支持 prefix 和 wildcard 规则匹配
function matchBashRule(rule: string, command: string): boolean {
  // 精确匹配
  if (rule === command) return true

  // Prefix 匹配: "npm:*"
  if (rule.endsWith(':*')) {
    const prefix = rule.slice(0, -2)
    return command.startsWith(prefix + ' ')
  }

  // Wildcard 匹配: "git *"
  if (rule.endsWith(' *')) {
    const base = rule.slice(0, -2)
    return command.startsWith(base)
  }

  return false
}
```

**规则示例**：
- `Bash` 或 `Bash(*)` - 所有命令
- `Bash(npm:*)` - npm 前缀
- `Bash(git *)` - git 后 wildcard

## 五、50+ 工具清单

### 5.1 文件操作

| 工具 | 职责 |
|------|------|
| `FileReadTool` | 读取文件（支持图片/PDF） |
| `FileWriteTool` | 写入文件 |
| `FileEditTool` | 编辑文件（字符串替换） |
| `GlobTool` | 文件模式搜索 |
| `GrepTool` | 内容搜索（ripgrep） |
| `LSPTool` | LSP 符号搜索 |

### 5.2 执行环境

| 工具 | 职责 |
|------|------|
| `BashTool` | Shell 执行 |
| `PowerShellTool` | PowerShell 执行 |

### 5.3 AI 协作

| 工具 | 职责 |
|------|------|
| `AgentTool` | 子代理系统 |
| `MCPTool` | MCP 工具调用 |

### 5.4 任务管理

| 工具 | 职责 |
|------|------|
| `TaskCreateTool` | 创建异步任务 |
| `TaskGetTool` | 获取任务状态 |
| `TaskUpdateTool` | 更新任务 |
| `TaskListTool` | 列出所有任务 |
| `TaskStopTool` | 停止任务 |
| `TaskOutputTool` | 获取任务输出 |

### 5.5 交互

| 工具 | 职责 |
|------|------|
| `AskUserQuestion` | 用户选择 |
| `EnterPlanMode` | 进入规划模式 |
| `ExitPlanMode` | 退出规划模式 |
| `TodoWrite` | Todo 管理 |

### 5.6 系统

| 工具 | 职责 |
|------|------|
| `WebFetch` | 获取网页内容 |
| `WebSearch` | 网络搜索 |
| `NotebookEdit` | Jupyter notebook 编辑 |
| `CronCreate/Delete/List` | 定时任务 |
| `Skill` | 技能调用 |

## 六、对 Astra Gateway 的启示

### 6.1 buildTool 模式

```python
# astra_gateway 工具工厂
from dataclasses import dataclass
from typing import Callable, Awaitable, Optional

@dataclass
class ToolDefinition:
    name: str
    description: str = ''
    input_schema: dict = {}
    output_schema: Optional[dict] = None
    call: Callable = None
    check_permissions: Callable = None

def build_tool(definition: ToolDefinition) -> dict:
    return {
        'name': definition.name,
        'description': definition.description or '',
        'input_schema': definition.input_schema or {'type': 'object'},
        'output_schema': definition.output_schema,
        'call': definition.call or default_call,
        'check_permissions': definition.check_permissions or default_check,
    }
```

### 6.2 权限检查模式

```python
# astra_gateway 权限检查
from enum import Enum

class PermissionBehavior(Enum):
    ALLOW = 'allow'
    DENY = 'deny'
    ASK = 'ask'
    PASSTHROUGH = 'passthrough'

@dataclass
class PermissionResult:
    behavior: PermissionBehavior
    message: Optional[str] = None
    updated_input: Optional[dict] = None

async def check_tool_permissions(
    tool_name: str,
    input_data: dict,
    context: dict
) -> PermissionResult:
    # 1. 检查 deny 规则
    if is_denied(tool_name, context):
        return PermissionResult(behavior=PermissionBehavior.DENY)

    # 2. 检查 ask 规则
    if should_ask(tool_name, context):
        return PermissionResult(behavior=PermissionBehavior.ASK)

    # 3. 检查 allow 规则
    if is_allowed(tool_name, context):
        return PermissionResult(behavior=PermissionBehavior.ALLOW)

    # 4. 默认 passthrough
    return PermissionResult(behavior=PermissionBehavior.PASSTHROUGH)
```

### 6.3 Bash 安全机制

```python
# astra_gateway Bash 安全检查
import shlex

DANGEROUS_COMMANDS = [
    'rm', 'sudo', 'chmod', 'chown',
    'eval', 'exec', 'source',
    'curl', 'wget', 'nc', 'ncat',
]

def check_bash_safety(command: str) -> tuple[bool, str]:
    """检查 Bash 命令安全性"""
    # 1. 解析命令
    try:
        parts = shlex.split(command)
    except ValueError as e:
        return False, f"Parse error: {e}"

    # 2. 检查危险命令
    base_cmd = parts[0] if parts else ''
    if base_cmd in DANGEROUS_COMMANDS:
        return False, f"Dangerous command: {base_cmd}"

    # 3. 检查命令注入模式
    injection_patterns = ['$(...', '`...', '||', '&&', ';']
    for pattern in injection_patterns:
        if pattern in command:
            return False, f"Potential injection: {pattern}"

    return True, "OK"
```

## 七、核心文件清单

| 文件 | 职责 |
|------|------|
| `/src/Tool.ts` | Tool 类型定义、buildTool |
| `/src/tools/BashTool/BashTool.ts` | Bash 执行（2600+ 行） |
| `/src/tools/AgentTool/AgentTool.tsx` | Agent 子代理 |
| `/src/tools/FileReadTool/FileReadTool.ts` | 文件读取 |
| `/src/tools/FileWriteTool/FileWriteTool.ts` | 文件写入 |
| `/src/tools/MCPTool/MCPTool.ts` | MCP 调用 |
| `/src/tools/shared/` | 共享工具 |