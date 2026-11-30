---
title: 权限控制系统架构报告
source: docs/CC_research/permission_control/permission_control_report.md
type: design
status: active
version: "1.0"
created: 2026-04-03
updated: 2026-04-03
owner: architect-agent
project: astra-gateway
---

# 权限控制系统架构报告

## 一、权限模式层次

### 1.1 模式定义

| 模式 | 标题 | 行为 |
|------|------|------|
| `default` | Default | 所有工具的标准权限提示 |
| `plan` | Plan Mode | 暂停执行进行规划；暂存 prePlanMode |
| `acceptEdits` | Accept edits | 自动批准工作目录内的文件编辑 |
| `bypassPermissions` | Bypass Permissions | 跳过所有权限检查（除安全检查） |
| `dontAsk` | Don't Ask | 将所有 'ask' 决策转换为 'deny' |
| `auto` | Auto mode | 使用 AI 分类器自动批准/阻止 |

### 1.2 模式优先级

```
1. dangerouslySkipPermissions CLI flag → bypassPermissions
2. --permission-mode CLI argument → 指定模式
3. settings.permissions.defaultMode → 配置模式
4. Default fallback → 'default'
```

### 1.3 模式转换

```
进入 Auto Mode:
  - 剥离危险权限（Bash(*), Bash(python:*), Agent(*), 等）
  - 设置 autoModeActive = true
  - 将剥离规则暂存到 strippedDangerousRules

退出 Auto Mode:
  - 从暂存恢复危险权限
  - 设置 autoModeActive = false
  - 触发退出附件通知

Plan Mode Entry:
  - 暂存当前模式到 prePlanMode
  - 如果 auto-mode opt-in + plan-use-auto，在 plan 期间激活分类器
```

## 二、权限检查管道

### 2.1 核心管道流程

```
Step 1a: 检查 deny 规则 → 返回 deny
Step 1b: 检查 ask 规则 → 返回 ask（除非沙箱自动允许）
Step 1c: Tool.checkPermissions() → 工具特定规则
Step 1d: Tool denied → 返回 deny
Step 1e: requiresUserInteraction() → 返回 ask（bypass 免疫）
Step 1f: 内容特定 ask 规则 → 返回 ask（bypass 免疫）
Step 1g: 安全检查 → 返回 ask（bypass 免疫）

Step 2a: bypassPermissions 模式 → 返回 allow
Step 2b: Tool allow 规则 → 返回 allow

Step 3: 将 'passthrough' 转换为 'ask'
```

### 2.2 Auto Mode 决策流程

```
1. If behavior !== 'ask' → 立即返回
2. If dontAsk mode → 转换为 deny
3. If auto mode active:
   a. 非分类器可批准 safetyCheck → 返回 ask
   b. requiresUserInteraction() → 返回 ask
   c. PowerShell 无 POWERSHELL_AUTO_MODE → 返回 ask
   d. acceptEdits 快速路径检查 → 如果安全则 allow
   e. Tool 在 SAFE_YOLO_ALLOWLISTED_TOOLS → allow
   f. 运行 classifyYoloAction() 分类器
   g. If shouldBlock → deny 带原因
   h. If unavailable + iron_gate_closed → deny
   i. If unavailable + !iron_gate_closed → 回退到 ask
   j. Else → allow
4. If shouldAvoidPermissionPrompts (headless) → 运行 hooks，然后 auto-deny
```

## 三、危险权限模式

### 3.1 跨平台代码执行

```javascript
['python', 'python3', 'node', 'deno', 'ruby', 'perl', 'npx', 'bunx',
 'bash', 'sh', 'ssh', 'curl', 'wget', ...]
```

### 3.2 危险 Bash 规则形态

- `Bash` 或 `Bash(*)` - 所有命令
- `Bash(python:*)` - 解释器前缀
- `Bash(python*)` - 通配符后缀
- `Bash(python *)` - 空格+通配符
- `Bash(python -*))` - 标志+通配符

### 3.3 Auto Mode 白名单

跳过分类器的工具：
```
Read, Grep, Glob, LSP, ToolSearch, ListMcpResources, ReadMcpResource,
TodoWrite, TaskCreate/Get/Update/List/Stop/Output, AskUserQuestion,
EnterPlanMode, ExitPlanMode, TeamCreate, TeamDelete, SendMessage, Sleep
```

## 四、ToolPermissionContext 结构

```typescript
type ToolPermissionContext = {
  mode: PermissionMode
  additionalWorkingDirectories: Map<string, AdditionalWorkingDirectory>
  alwaysAllowRules: ToolPermissionRulesBySource
  alwaysDenyRules: ToolPermissionRulesBySource
  alwaysAskRules: ToolPermissionRulesBySource
  isBypassPermissionsModeAvailable: boolean
  isAutoModeAvailable?: boolean
  strippedDangerousRules?: ToolPermissionRulesBySource  // Auto mode 暂存
  shouldAvoidPermissionPrompts?: boolean  // Headless agent mode
  awaitAutomatedChecksBeforeDialog?: boolean
  prePlanMode?: PermissionMode  // 进入 plan 前的模式
}
```

## 五、拒绝追踪机制

```javascript
DENIAL_LIMITS = {
  maxConsecutive: 3,  // 3 次连续拒绝 → 回退到提示
  maxTotal: 20,       // 20 次总拒绝 → 回退到提示
}
```

## 六、核心文件清单

| 文件 | 职责 |
|------|------|
| `permissionSetup.ts` | 模式初始化、危险权限剥离、模式转换 |
| `permissions.ts` | 核心权限管道、规则检查、分类器集成 |
| `dangerousPatterns.ts` | 危险命令模式（解释器、shell 等） |
| `yoloClassifier.ts` | Auto mode AI 分类器、transcript 构建、API 调用 |
| `classifierDecision.ts` | 跳过分类器的工具白名单 |
| `denialTracking.ts` | 连续拒绝限制和回退逻辑 |
| `PermissionMode.ts` | 模式定义、标题、颜色 |
| `PermissionRule.ts` | 规则值 schema（toolName + ruleContent） |

## 七、对 Astra Gateway 的启示

### 7.1 权限模式简化建议

```python
type AstraPermissionMode =
  | 'default'    # 通过飞书交互式提示
  | 'auto'       # AI 分类器 + 危险模式阻止
  | 'bypass'     # 完全自动批准（仅管理员，带熔断器）
```

**说明：**
- `dontAsk` → 相当于 auto-deny（gateway 不适用）
- `acceptEdits` → 可合并到 `auto` mode 的快速路径

### 7.2 危险模式阻止（必须实现）

```python
# 在任何分类器运行前阻止这些模式
DANGEROUS_PATTERNS = [
  # 代码执行解释器
  'python', 'python3', 'node', 'deno', 'ruby', 'perl', 'php', 'lua',
  # 包运行器
  'npx', 'bunx', 'npm run', 'yarn run', 'pnpm run',
  # Shell 逃逸
  'bash', 'sh', 'zsh', 'fish', 'ssh',
  # Eval/exec
  'eval', 'exec', 'env', 'xargs', 'sudo',
]

def is_dangerous_bash_rule(tool_name: str, rule_content: Optional[str]) -> bool:
    if tool_name != 'Bash':
        return False
    if not rule_content or rule_content == '*':
        return True

    content = rule_content.strip().lower()
    for pattern in DANGEROUS_PATTERNS:
        if content == pattern:
            return True
        if content == f"{pattern}:*":
            return True
        if content == f"{pattern}*":
            return True
    return False
```

### 7.3 分类器集成

两阶段模式：
```
Stage 1 (fast):
  - max_tokens=64
  - 立即 <block>yes/no</block> 决策
  - 如果允许 → 立即返回

Stage 2 (thinking):
  - max_tokens=4096
  - 链式思考推理
  - 最终 <block>yes/no</block> 带原因
```

### 7.4 熔断器模式

```python
async def check_circuit_breaker() -> bool:
    state = await redis.get('astra:auto-mode:state')
    return state != 'disabled'
```

### 7.5 Headless Agent 模式

```python
# 从 permissions.ts
if should_avoid_permission_prompts:
    # 先运行 PermissionRequest hooks
    hook_decision = await run_permission_request_hooks_for_headless_agent(...)
    if hook_decision:
        return hook_decision

    # 如果没有 hook 提供决策，自动拒绝
    return {'behavior': 'deny', 'message': AUTO_REJECT_MESSAGE(tool.name)}
```

### 7.6 规则来源简化

```python
type AstraRuleSource =
  | 'consumer_config'  # 每消费者设置
  | 'admin_policy'     # 组织策略
  | 'session'          # 运行时覆盖
```