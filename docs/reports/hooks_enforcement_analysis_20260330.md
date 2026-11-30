---
title: Claude Code Hooks 强制执行方案分析
source: docs/reports/hooks_enforcement_analysis_20260330.md
type: report
status: active
version: "1.0"
created: 2026-03-30
updated: 2026-03-30
owner: astra
---

# Claude Code Hooks 强制执行方案分析

## 1. Hook 类型深度解析

### 1.1 PreToolUse（前置拦截）

**触发时机**: 工具执行前
**输入格式**: JSON（包含工具名和参数）
**输出行为**:
- `exit 0`: 允许执行（继续原始请求）
- `exit 1`: 阻止执行（显示 hook 的 stdout 作为错误消息）
- **参数修改**: 通过 stdout 输出修改后的 JSON 可替换原始参数（需验证）

**当前实现案例** (`check_file_size.sh`):
```bash
INPUT=$(cat)
FILE_PATH=$(echo "$INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('input',{}).get('file_path',''))")

if [ "$LINES" -gt 500 ] && [ "$LIMIT" -eq 0 ]; then
  echo "文件 ${FILE_PATH} 有 ${LINES} 行，超过阈值"
  exit 1  # 阻止执行
fi
exit 0  # 允许执行
```

### 1.2 PostToolUse（后置处理）

**触发时机**: 工具执行后
**输入格式**: JSON（包含工具名、参数、执行结果）
**输出行为**: 不影响原工具结果，用于附加处理

**当前实现案例** (`auto_feishu_sync_v4.sh`):
```bash
INPUT=$(cat)
REPLY=$(echo "$INPUT" | python3 -c "提取输出内容...")
# 发送到飞书（不影响原工具结果）
curl -s -X POST http://localhost:8000/api/v1/messages/send ...
exit 0
```

### 1.3 Stop（会话结束）

**触发时机**: 会话终止时
**用途**: 清理、汇总、最终验证

### 1.4 Notification（事件通知）

**触发时机**: 特定事件发生时
**用途**: 状态变更通知

---

## 2. Hook 能做什么

### 2.1 PreToolUse 核心能力

| 能力 | 实现方式 | 效果 |
|------|----------|------|
| **阻止执行** | `exit 1` + 输出错误消息 | 工具不执行，消息显示给用户 |
| **验证参数** | 解析 JSON，检查参数值 | 符合规则则 `exit 0`，否则 `exit 1` |
| **修改参数** | stdout 输出新 JSON（理论上） | 替换原始参数，需验证支持度 |
| **添加警告** | stdout 输出提示 + `exit 0` | 显示警告但仍执行 |

### 2.2 PostToolUse 核心能力

| 能力 | 实现方式 | 效果 |
|------|----------|------|
| **处理结果** | 解析工具输出 JSON | 读取执行结果 |
| **触发后续动作** | 在 hook 中执行其他命令 | 自动化流程 |
| **记录日志** | 写入日志文件 | 审计追踪 |

---

## 3. 强制文件路径规范方案

### 3.1 问题背景

用户诉求：不靠自觉，靠强制。防止 Claude 在根目录创建散落文档，强制写入 `outputs/` 或 `docs/` 目录。

### 3.2 方案 A：PreToolUse 验证 + 阻止

**原理**: 拦截 Write/Edit 工具，检查路径是否违规，违规则阻止。

**Hook 配置** (`settings.json`):
```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/enforce_doc_path.sh"
          }
        ]
      },
      {
        "matcher": "Edit",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/enforce_doc_path.sh"
          }
        ]
      }
    ]
  }
}
```

**Hook 脚本** (`enforce_doc_path.sh`):
```bash
#!/bin/bash
# 强制文档路径规范 Hook
# 规则：.md 文件必须写入 docs/ 或 outputs/ 目录

INPUT=$(cat)

# 解析参数
FILE_PATH=$(echo "$INPUT" | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    # 参数可能在 'input' 或直接在顶层
    params = data.get('input', data)
    print(params.get('file_path', ''))
except:
    print('')
" 2>/dev/null)

# 获取项目根目录（从环境变量或配置）
PROJECT_ROOT="${PROJECT_ROOT:-/path/to/astra-gateway}"

# 允许的例外文件（根目录白名单）
WHITELIST="CLAUDE.md|README.md|CHANGELOG.md|LICENSE.md"

# 检查规则
if [ -n "$FILE_PATH" ]; then
    # 相对路径转绝对路径
    if [[ "$FILE_PATH" != /* ]]; then
        FILE_PATH="$PROJECT_ROOT/$FILE_PATH"
    fi

    # 检查是否是 .md 文件
    if [[ "$FILE_PATH" == *.md ]]; then
        # 检查是否在白名单
        BASENAME=$(basename "$FILE_PATH")
        if echo "$BASENAME" | grep -qE "^($WHITELIST)$"; then
            exit 0  # 白名单允许
        fi

        # 检查是否在允许目录
        REL_PATH="${FILE_PATH#$PROJECT_ROOT/}"
        if [[ "$REL_PATH" != docs/* ]] && [[ "$REL_PATH" != outputs/* ]]; then
            # 违规：阻止并提示
            echo "文档路径违规：$FILE_PATH"
            echo ""
            echo "规则：.md 文件必须写入以下目录之一："
            echo "  - docs/          （设计文档、规范）"
            echo "  - outputs/       （输出报告）"
            echo ""
            echo "根目录仅允许：CLAUDE.md, README.md, CHANGELOG.md"
            echo ""
            echo "请修改路径为：docs/$BASENAME 或 outputs/$BASENAME"
            exit 1
        fi
    fi
fi

exit 0
```

### 3.3 方案 B：PreToolUse 参数重写（理论方案）

**原理**: 检测违规路径时，自动重写为目标路径。

**问题**:
- Claude Code 是否支持通过 stdout 返回修改后的参数？
- 需要验证：hook 输出的 JSON 能否替换原始请求？

**假设可用的脚本**:
```bash
#!/bin/bash
# 尝试参数重写（需验证 Claude Code 是否支持）

INPUT=$(cat)

FILE_PATH=$(echo "$INPUT" | python3 -c "提取 file_path...")
PROJECT_ROOT="/path/to/astra-gateway"

# 如果违规，输出修改后的 JSON
if [[ "$FILE_PATH" == *.md ]] && [[ "$FILE_PATH" != */docs/* ]] && [[ "$FILE_PATH" != */outputs/* ]]; then
    BASENAME=$(basename "$FILE_PATH")

    # 输出修改后的 JSON
    echo "$INPUT" | python3 -c "
import sys, json
data = json.load(sys.stdin)
params = data.get('input', data)
params['file_path'] = 'outputs/$BASENAME'
print(json.dumps(data))
"
    # exit 0 让修改后的参数生效
    exit 0
fi

# 不违规则输出原始 JSON
cat
exit 0
```

**验证方法**:
1. 创建测试 hook 脚本
2. 尝试写入违规路径
3. 检查实际写入位置

### 3.4 方案 C：PostToolUse 自动移动

**原理**: 文件创建后，自动检测并移动到正确目录。

**Hook 配置**:
```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Write",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/move_doc_to_outputs.sh"
          }
        ]
      }
    ]
  }
}
```

**Hook 脚本** (`move_doc_to_outputs.sh`):
```bash
#!/bin/bash
# PostToolUse: 自动移动违规文档到 outputs/

INPUT=$(cat)

FILE_PATH=$(echo "$INPUT" | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    params = data.get('input', data)
    # Write 成功后，从结果或参数获取路径
    result = data.get('tool_response', {})
    print(result.get('path', params.get('file_path', '')))
except:
    print('')
" 2>/dev/null)

PROJECT_ROOT="${PROJECT_ROOT:-/path/to/astra-gateway}"

if [ -n "$FILE_PATH" ] && [ -f "$FILE_PATH" ]; then
    if [[ "$FILE_PATH" == *.md ]]; then
        BASENAME=$(basename "$FILE_PATH")
        REL_PATH="${FILE_PATH#$PROJECT_ROOT/}"

        # 白名单跳过
        WHITELIST="CLAUDE.md|README.md|CHANGELOG.md|LICENSE.md"
        if echo "$BASENAME" | grep -qE "^($WHITELIST)$"; then
            exit 0
        fi

        # 违规则移动
        if [[ "$REL_PATH" != docs/* ]] && [[ "$REL_PATH" != outputs/* ]]; then
            TARGET_DIR="$PROJECT_ROOT/outputs"
            mkdir -p "$TARGET_DIR"
            TARGET_PATH="$TARGET_DIR/$BASENAME"

            # 移动文件
            mv "$FILE_PATH" "$TARGET_PATH"

            # 通知（写到 stderr 不影响原工具结果）
            >&2 echo ""
            >&2 echo "已自动移动文档："
            >&2 echo "  从: $FILE_PATH"
            >&2 echo "  到: $TARGET_PATH"
            >&2 echo ""
        fi
    fi
fi

exit 0
```

**优点**:
- 不阻止 Claude 的行为，而是自动修正
- 用户体验更平滑

**缺点**:
- 文件已被写入错误位置（虽然自动移动了）
- Claude 的后续引用路径可能不一致

---

## 4. 方案对比

| 方案 | 时机 | 效果 | Claude 感知 | 实现难度 |
|------|------|------|-------------|----------|
| **A: 验证阻止** | PreToolUse | 阻止违规操作 | 明确知道违规并需修正 | 低 |
| **B: 参数重写** | PreToolUse | 自动修正路径 | 不感知（路径被改） | 中（需验证支持） |
| **C: 自动移动** | PostToolUse | 执行后修正 | 可能引用旧路径 | 低 |

---

## 5. Hooks 的局限性

### 5.1 技术局限

1. **参数修改不确定**: PreToolUse 通过 stdout 返回修改后的 JSON 是否生效，需实际验证。

2. **路径引用问题**: PostToolUse 移动文件后，Claude 的后续引用可能仍用旧路径。

3. **非标准输出干扰**: Hook 的 stderr/stdout 可能干扰 MCP 协议（HTTP MCP 场景）。

4. **性能开销**: 每个 Write/Edit 都触发 hook，可能有延迟。

### 5.2 Claude 可绕过的方式

1. **使用 Bash 创建文件**: `echo "content" > file.md` 不触发 Write hook。

   解决方案: 添加 Bash hook 检查命令中的文件路径。

2. **批量操作**: 一次性写入多个文件可能被漏检。

3. **路径编码**: 使用特殊字符编码可能绕过简单匹配。

### 5.3 增强方案：覆盖所有入口

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write",
        "hooks": [{ "type": "command", "command": "...enforce_doc_path.sh" }]
      },
      {
        "matcher": "Edit",
        "hooks": [{ "type": "command", "command": "...enforce_doc_path.sh" }]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Bash",
        "hooks": [{ "type": "command", "command": "...check_bash_file_creation.sh" }]
      }
    ]
  }
}
```

**Bash 检查脚本** (`check_bash_file_creation.sh`):
```bash
#!/bin/bash
# 检查 Bash 命令是否创建违规文档

INPUT=$(cat)
CMD=$(echo "$INPUT" | python3 -c "提取 command...")

# 检查命令中的文件创建操作
# 匹配: echo > file, cat > file, touch file, mv file, cp file 等

if echo "$CMD" | grep -qE '(echo|cat|printf|touch|mv|cp).*>\s*[^/]*\.md'; then
    # 提取目标文件
    TARGET=$(echo "$CMD" | grep -oE '>\s*[^[:space:]]+' | sed 's/> //' | head -1)

    if [ -n "$TARGET" ]; then
        # 检查路径规则
        # ...同 enforce_doc_path.sh 的逻辑
    fi
fi

exit 0
```

---

## 6. 推荐实施路径

### Phase 1: 验证阶段

1. 创建测试 hook 验证参数重写是否支持
2. 确认 PreToolUse stdout 返回的 JSON 能否替换参数

### Phase 2: 实施阶段

如果参数重写支持，使用方案 B（最佳体验）。
如果不支持，使用方案 A（明确阻止）。

### Phase 3: 补强阶段

添加 Bash hook 防止通过命令行绕过。

---

## 7. 最终建议

**推荐方案**: 方案 A（验证阻止） + Bash 补强

理由：
1. 参数重写支持不确定，阻止方案最可靠
2. 明确的错误消息帮助 Claude 学习规则
3. PostToolUse 移动会导致路径引用混乱
4. Bash hook 覆盖更多入口

**实施优先级**:
1. PreToolUse Write/Edit hook（核心）
2. PostToolUse Bash hook（补强）
3. Stop hook 会话结束验证（可选）

---

## 8. 附录：完整配置示例

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Read",
        "hooks": [{ "type": "command", "command": "~/.claude/hooks/check_file_size.sh" }]
      },
      {
        "matcher": "Write",
        "hooks": [{ "type": "command", "command": "~/.claude/hooks/enforce_doc_path.sh" }]
      },
      {
        "matcher": "Edit",
        "hooks": [{ "type": "command", "command": "~/.claude/hooks/enforce_doc_path.sh" }]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Bash",
        "hooks": [{ "type": "command", "command": "~/.claude/hooks/check_bash_file_creation.sh" }]
      },
      {
        "matcher": "!Bash",
        "hooks": [{ "type": "command", "command": "~/.claude/hooks/status_display.sh" }]
      }
    ],
    "Stop": [
      {
        "hooks": [{ "type": "command", "command": "~/.claude/hooks/session_cleanup.sh" }]
      }
    ]
  }
}
```