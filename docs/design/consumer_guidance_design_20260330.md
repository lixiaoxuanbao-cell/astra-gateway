---
title: Consumer 专属引导内容设计方案
source: docs/design/consumer_guidance_design_20260330.md
type: design
status: superseded-partial
version: "1.0"
created: 2026-03-30
updated: 2026-03-31
superseded_by: multi_dimension_isolation_design_20260331.md
note: 核心内容（ConsumerAdapter接口、模板管理、Consumer差异化策略）待整合到权威文档
owner: astra
project: astra_gateway
review_cycle: quarterly
---

# Consumer 专属引导内容设计方案

> 设计各 Consumer（Claude Code、Antigravity、Cursor）的专属引导内容，使其按照平台要求执行任务。

## 1. 设计目标

### 1.1 核心问题

当前 Claude Code 使用全局 CLAUDE.md，无法区分：
- 不同 Session 的项目上下文
- 不同用户的工作区隔离
- 动态变化的会话信息

### 1.2 产品价值

**"一个消费者一个指令"** - 每个消费者获得专属的引导内容，包含：
- 当前 Session 的项目路径和上下文
- 产出物写入位置（outputs/）
- 用户信息和权限范围
- 平台级规则和约束

### 1.3 设计原则

| 原则 | 说明 |
|------|------|
| 平台无关 | 引导内容模板由 ConsumerAdapter 管理，平台层不感知具体格式 |
| 动态生成 | Session 创建时动态渲染，包含实时变量 |
| 安全隔离 | 用户级隔离，禁止跨用户访问 |
| 产出归档 | 明确指定 outputs/ 为文档写入目录 |

---

## 2. Consumer 差异化策略

### 2.1 消费者能力矩阵

| Consumer | 配置文件 | 注入方式 | Resume 支持 | Hooks 支持 | 记忆机制 |
|----------|----------|----------|-------------|------------|----------|
| Claude Code | `CLAUDE.md` | clipboard/cli | Yes | Yes | `MEMORY.md` |
| Antigravity | `.antigravity.yaml`（假设） | clipboard | No | No | 无 |
| Cursor | `.cursorrules` | clipboard | No | No | 无 |

### 2.2 引导内容分层

```
平台层 .astra/
  ├── session.json       # 会话元数据（所有消费者通用）
  └── context.md         # 平台上下文（消费者可读取）

消费者层 consumer/
  ├── CLAUDE.md          # Claude Code 指令
  ├── .cursorrules       # Cursor 规则
  ├── .antigravity.yaml  # Antigravity 配置（假设）
  └── memory/            # Claude Code 记忆目录
      └── MEMORY.md      # 跨会话记忆

工作层 workspace/        # 消费者进程 cwd
  └── (配置文件复制到此)
```

### 2.3 各消费者适配策略

#### Claude Code

| 特性 | 适配方式 |
|------|----------|
| 配置文件 | `CLAUDE.md` 放置于 workspace/ 目录 |
| 记忆文件 | `memory/MEMORY.md` 放置于 workspace/memory/ |
| Hooks | 可加载全局 hooks（用户可选） |
| Resume | 支持 `--resume {session_id}` 命令 |

#### Cursor

| 特性 | 适配方式 |
|------|----------|
| 配置文件 | `.cursorrules` 放置于 workspace/ 目录 |
| 记忆文件 | 无（Cursor 无自维护记忆机制） |
| Hooks | 不支持 |
| Resume | 不支持（每次新会话） |

#### Antigravity（假设）

| 特性 | 适配方式 |
|------|----------|
| 配置文件 | `.antigravity.yaml` 或内嵌配置 |
| 记忆文件 | 无 |
| Hooks | 不支持 |
| Resume | 不支持 |

---

## 3. Session 级 CLAUDE.md 内容模板

### 3.1 模板结构

```markdown
# Astra Session: {{ session_id }}

> 这是 Astra Gateway 为您创建的专属 Session。所有产出物将自动归档。

## Session 信息

- **Session ID**: `{{ session_id }}`
- **项目名称**: {{ project_name }}
- **用户**: {{ user_name }}（{{ user_id }}）
- **创建时间**: {{ created_at }}
- **渠道**: {{ channel_name }}（{{ chat_type }}）

## 工作区路径

- **工作目录**: `{{ workspace_path }}`
- **产出物目录**: `{{ outputs_path }}`

## 核心规则

### 产出物归档（强制）

所有生成的文档、代码片段、报告必须写入 `outputs/` 目录：

```
outputs/
  ├── docs/          # 文档（.md 文件）
  ├── code/          # 代码片段（示例、模板）
  └── reports/       # 分析报告
```

**禁止**：
- 在 workspace 根目录创建散落的 .md 文件
- 在 outputs/ 外创建文档类文件

### 用户上下文

您正在为用户 **{{ user_name }}** 服务：
- 用户通过飞书与您交互
- 所有回复将同步推送飞书
- 用户主要在飞书沟通，不在终端前

### 飞书通信规则（强制）

1. **双通道同步**：所有回复必须同时输出到终端和飞书
2. **卡片格式**：使用飞书卡片消息（title + content）
3. **凭证**：
   - api_key: `{{ feishu_api_key }}`
   - api_secret: `{{ feishu_api_secret }}`
   - bot_id: `{{ bot_id }}`
   - message_type: `card`

### 禁止事项

- 使用 AskUserQuestion 工具（用户不在终端）
- 使用 ExitPlanMode 工具（与飞书通信冲突）
- 只回复终端不发飞书

## 项目规则（可选）

{{ project_rules }}

---

*此内容由 Astra Gateway 动态生成，Session ID: {{ session_id }}*
```

### 3.2 动态变量清单

| 变量 | 来源 | 示例值 |
|------|------|--------|
| `session_id` | GatewaySession.session_id | `gw_sess_a1b2c3d4` |
| `project_name` | GatewaySession.project_name 或自动生成 | `20260330_需求分析` |
| `user_name` | GatewaySession.user_name | `张三` |
| `user_id` | GatewaySession.user_id | `ou_xxxx` |
| `created_at` | GatewaySession.created_at | `2026-03-30T10:00:00Z` |
| `channel_name` | ChannelAdapter.display_name | `飞书` |
| `chat_type` | GatewaySession.chat_type | `p2p` / `group` |
| `workspace_path` | WorkspaceManager 计算 | `/data/workspaces/user_xxx/gw_sess_xxx/workspace` |
| `outputs_path` | WorkspaceManager 计算 | `/data/workspaces/user_xxx/gw_sess_xxx/outputs` |
| `feishu_api_key` | 环境变量 / Bot 配置 | `claude_xxx` |
| `feishu_api_secret` | 环境变量 / Bot 配置 | `xxx` |
| `bot_id` | GatewaySession.bot_id | `astra` |
| `project_rules` | 用户自定义规则（可选） | `产品经理角色设定...` |

### 3.3 飞书凭证安全策略

**方案 A：环境变量注入（推荐）**

```python
# ConsumerAdapter.setup_workspace() 中
feishu_api_key = os.environ.get("FEISHU_API_KEY", "")
feishu_api_secret = os.environ.get("FEISHU_API_SECRET", "")

# 模板渲染时传入
template.render(
    feishu_api_key=feishu_api_key,
    feishu_api_secret=feishu_api_secret,
    ...
)
```

**方案 B：动态引用（更安全）**

模板中不直接写凭证，而是写引用路径：

```markdown
### 飞书通信凭证

凭证存储于 `.astra/secrets.json`（自动加载）：
- api_key: 引用 `secrets.api_key`
- api_secret: 引用 `secrets.api_secret`
```

然后在 workspace 启动时，由适配器创建 `.astra/secrets.json`：

```json
{
  "api_key": "claude_xxx",
  "api_secret": "xxx",
  "bot_id": "astra"
}
```

**建议**：采用方案 B，凭证不直接暴露在 CLAUDE.md 文本中。

---

## 4. Cursor 规则模板

### 4.1 `.cursorrules` 模板

```markdown
# Astra Session: {{ session_id }}

## Project Context

- Session ID: {{ session_id }}
- User: {{ user_name }}
- Workspace: {{ workspace_path }}

## Output Rules

All generated files must be saved to `outputs/` directory:
- docs/ for markdown files
- code/ for code snippets
- reports/ for analysis reports

## Communication

User communicates via Feishu, not terminal. All responses must be synced to Feishu.

## Forbidden

- Do not use terminal interactive prompts
- Do not create scattered files in workspace root
```

### 4.2 Cursor 限制

Cursor 不支持：
- 自维护记忆文件
- Hooks 机制
- Session Resume

因此 `.cursorrules` 是静态规则文件，不包含复杂交互指令。

---

## 5. 引导内容动态生成机制

### 5.1 生成时机

|时机| 操作 | 调用者 |
|------|------|--------|
| Session 创建 | `setup_workspace()` 渲染模板 | SessionOrchestrator |
| Session 恢复 | 检查并更新模板（如有变更） | SessionOrchestrator |
| 规则更新 | 用户修改 project_rules 时重新渲染 | API endpoint |

### 5.2 ConsumerAdapter 接口扩展

```python
class ConsumerAdapter(ABC):

    @abstractmethod
    def render_guidance(
        self,
        session: GatewaySession,
        context: dict,
        workspace_root: Path,
    ) -> str:
        """渲染消费者专属引导内容

        Args:
            session: 网关会话对象
            context: 平台上下文（从 .astra/context.md 解析）
            workspace_root: 工作区根目录

        Returns:
            渲染后的引导内容文本
        """
```

### 5.3 ClaudeCodeAdapter 实现

```python
class ClaudeCodeAdapter(ConsumerAdapter):

    def render_guidance(
        self,
        session: GatewaySession,
        context: dict,
        workspace_root: Path,
    ) -> str:
        """渲染 CLAUDE.md"""

        # 1. 加载模板
        template_path = self._template_dir / "CLAUDE.md.j2"

        if not template_path.exists():
            return self._generate_default_guidance(session, context, workspace_root)

        # 2. 准备变量
        variables = {
            "session_id": session.session_id,
            "project_name": session.project_name or self._generate_project_name(session),
            "user_name": session.user_name or "用户",
            "user_id": session.user_id,
            "created_at": session.created_at.isoformat() + "Z",
            "channel_name": context.get("channel_name", "飞书"),
            "chat_type": session.chat_type,
            "workspace_path": str(workspace_root / "workspace"),
            "outputs_path": str(workspace_root / "outputs"),
            "bot_id": session.bot_id,
            "project_rules": context.get("project_rules", ""),
            # 飞书凭证采用方案 B：写入 secrets.json
        }

        # 3. 渲染模板
        env = Environment(
            loader=FileSystemLoader(str(self._template_dir)),
            keep_trailing_newline=True,
        )
        template = env.get_template("CLAUDE.md.j2")
        return template.render(**variables)

    def setup_workspace(
        self,
        workspace_root: Path,
        session: GatewaySession,
        context: dict,
    ) -> None:
        """设置工作区"""

        consumer_dir = workspace_root / "consumer"
        consumer_dir.mkdir(parents=True, exist_ok=True)

        work_dir = workspace_root / "workspace"
        work_dir.mkdir(parents=True, exist_ok=True)

        # 1. 渲染并写入 CLAUDE.md（直接复制，不使用符号链接）
        claude_md_content = self.render_guidance(session, context, workspace_root)
        claude_md_path = work_dir / "CLAUDE.md"
        claude_md_path.write_text(claude_md_content)

        # 2. 创建 memory 目录并写入初始 MEMORY.md
        memory_dir = work_dir / "memory"
        memory_dir.mkdir(exist_ok=True)

        memory_content = self._generate_initial_memory(session)
        memory_path = memory_dir / "MEMORY.md"
        memory_path.write_text(memory_content)

        # 3. 写入飞书凭证到 secrets.json（方案 B）
        secrets = {
            "api_key": os.environ.get("FEISHU_API_KEY", ""),
            "api_secret": os.environ.get("FEISHU_API_SECRET", ""),
            "bot_id": session.bot_id,
        }
        secrets_path = workspace_root / ".astra" / "secrets.json"
        secrets_path.write_text(json.dumps(secrets, indent=2))
```

### 5.4 模板文件存储位置

```
configs/
  └── workspace_templates/
      ├── claude_code/
      │   ├── CLAUDE.md.j2        # Claude Code 指令模板
      │   └── MEMORY.md.j2       # 记忆文件模板（可选）
      ├── cursor/
      │   └── .cursorrules.j2    # Cursor 规则模板
      └── antigravity/
          └── .antigravity.yaml.j2  # Antigravity 配置模板（假设）
```

---

## 6. 用户级隔离实现

### 6.1 目录结构（最终方案）

```
data/workspaces/
  {user_id}/                    # 用户级隔离
    gw_sess_{uuid}/             # Session 项目目录
      .astra/                   # 平台层元数据
        session.json            # 会话元数据
        context.md              # 平台上下文
        secrets.json            # 飞书凭证（安全存储）
      consumer/                 # 消费者适配层
        CLAUDE.md               # Claude Code 指令（备份）
      outputs/                  # 产出物目录
        docs/
        code/
        reports/
      attachments/              # 用户上传附件
      workspace/                # Claude 工作目录（cwd）
        CLAUDE.md               # 工作副本（直接文件）
        memory/
          MEMORY.md             # 记忆文件
```

### 6.2 工作区路径计算

```python
class WorkspaceManager:

    def get_workspace_path(
        self,
        user_id: str,
        session_id: str,
    ) -> Path:
        """计算工作区路径（含用户隔离）"""

        # 验证 user_id 和 session_id 格式
        if not self._validate_user_id(user_id):
            raise ValueError(f"Invalid user_id: {user_id}")

        if not self._validate_session_id(session_id):
            raise ValueError(f"Invalid session_id: {session_id}")

        return self._root / user_id / session_id / "workspace"

    def get_outputs_path(
        self,
        user_id: str,
        session_id: str,
    ) -> Path:
        """计算产出物路径"""
        return self._root / user_id / session_id / "outputs"
```

### 6.3 安全验证

```python
def validate_user_isolation(workspace_root: Path, user_id: str) -> bool:
    """验证用户隔离

    确保 workspace_root 位于正确的 user_id 目录下。
    """
    expected_parent = workspace_root.parent.parent  # {user_id}/
    if expected_parent.name != user_id:
        return False
    return True

def validate_no_escape_links(workspace_root: Path) -> bool:
    """验证无逃逸符号链接

    检查工作区内所有符号链接指向均在工作区内。
    """
    root = workspace_root.resolve()
    for item in workspace_root.rglob('*'):
        if item.is_symlink():
            target = item.resolve()
            try:
                target.relative_to(root)
            except ValueError:
                return False  # 逃逸符号链接
    return True
```

---

## 7. 产出物归档规则

### 7.1 文档写入约束

CLAUDE.md 中明确告知 Claude：

```markdown
## 产出物归档（强制）

所有生成的文档必须写入 `{{ outputs_path }}/docs/` 目录：

- 设计文档：`outputs/docs/design/`
- 报告文档：`outputs/docs/reports/`
- PRD 文档：`outputs/docs/prd/`

**禁止在 workspace 根目录创建 .md 文件。**
```

### 7.2 产出物目录结构

```
outputs/
  ├── docs/
  │   ├── design/           # 设计文档
  │   ├── reports/          # 分析报告
  │   ├── prd/              # 产品需求文档
  │   └── review/           # 评审记录
  ├── code/
  │   ├── snippets/         # 代码片段
  │   ├── templates/        # 代码模板
  │   └── examples/         # 示例代码
  └── reports/
      ├── audit/            # 审计报告
      ├── test/             # 测试报告
      └── bug/              # Bug 报告
```

### 7.3 产出物推送机制

Session 结束时，自动推送 outputs/ 内容到飞书：

```python
class SessionOrchestrator:

    def finalize_session(
        self,
        session: GatewaySession,
    ) -> list[str]:
        """Session 结束时推送产出物"""

        workspace = Path(session.workspace_path)
        outputs = workspace / "outputs"

        # 收集所有文档
        docs = list(outputs.rglob("*.md"))

        # 推送到飞书文档库
        pushed_urls = []
        for doc in docs:
            url = self._push_to_feishu(doc, session)
            pushed_urls.append(url)

        return pushed_urls
```

---

## 8. 记忆文件（MEMORY.md）设计

### 8.1 记忆文件作用

Claude Code 自维护的跨会话记忆，用于：
- 记录用户偏好
- 记录项目关键信息
- 记录已知问题和技术债务

### 8.2 初始记忆模板

```markdown
# Astra Gateway 记忆索引

> 项目规则和架构见 CLAUDE.md，此处仅记录跨会话的动态知识。

## 版本
- 当前: {{ version }}

## 已知问题 & 经验
- WebSocket receiver 所有线程为 daemon=True，主线程退出则全部死亡
- 网络波动时 lark_oapi SDK 会持续重连但无指数退避
- 无进程守护机制，崩溃后不会自动重启

## 交互纪律（严格遵守）
- 禁止使用 AskUserQuestion / ExitPlanMode 等终端交互式控件
- 所有确认、选择、补充信息通过飞书卡片消息完成

## 飞书通信凭证
- api_key: 引用 `.astra/secrets.json`
- api_secret: 引用 `.astra/secrets.json`
- bot_id: `{{ bot_id }}`
- message_type: `card` (必须用卡片格式)

## 详细参考
- 工具使用指南: {{ tool_guide_path }}
- Session 管理: {{ session_management_path }}
```

### 8.3 记忆文件更新策略

| 场景 | 更新方式 |
|------|----------|
| Claude 发现新问题 | Claude 自维护追加 |
| Session 恢复 | 平台检查并补充最新凭证 |
| 项目版本更新 | 平台更新版本字段 |

---

## 9. 实施计划

### Phase 1：模板文件创建（1天）

1. 创建模板目录结构
2. 编写 CLAUDE.md.j2 模板
3. 编写 MEMORY.md.j2 模板
4. 编写 .cursorrules.j2 模板

### Phase 2：ConsumerAdapter 实现（2天）

1. 扩展 ConsumerAdapter 接口（`render_guidance()`）
2. 实现 ClaudeCodeAdapter.render_guidance()
3. 实现用户级隔离路径计算
4. 实现飞书凭证安全存储

### Phase 3：SessionOrchestrator 集成（1天）

1. Session 创建时调用 setup_workspace()
2. Session 恢复时检查模板更新
3. Session 结束时推送产出物

### Phase 4：测试验证（1天）

1. 验证 CLAUDE.md 内容正确
2. 验证用户隔离有效
3. 验证产出物归档路径正确
4. 验证飞书凭证安全存储

---

## 10. 验收标准

| 检查项 | 验收标准 |
|--------|----------|
| 模板渲染 | CLAUDE.md 包含正确 session_id、user_name、workspace_path |
| 用户隔离 | 两个不同用户的 workspace 路径不同 |
| 产出物路径 | CLAUDE.md 中明确指定 outputs/ 为文档写入目录 |
| 飞书凭证 | 凭证不直接暴露在 CLAUDE.md 文本中 |
| 记忆文件 | MEMORY.md 包含项目关键信息 |
| 安全验证 | 无逃逸符号链接，路径不越界 |

---

## 附录：模板完整示例

### A.1 CLAUDE.md.j2 模板

```jinja2
# Astra Session: {{ session_id }}

> 这是 Astra Gateway 为您创建的专属 Session。所有产出物将自动归档。

## Session 信息

- **Session ID**: `{{ session_id }}`
- **项目名称**: {{ project_name }}
- **用户**: {{ user_name }}（{{ user_id }}）
- **创建时间**: {{ created_at }}
- **渠道**: {{ channel_name }}（{{ chat_type }}）

## 工作区路径

- **工作目录**: `{{ workspace_path }}`
- **产出物目录**: `{{ outputs_path }}`

## 核心规则

### 产出物归档（强制）

所有生成的文档、代码片段、报告必须写入 `outputs/` 目录：

```
outputs/
  ├── docs/          # 文档（.md 文件）
  ├── code/          # 代码片段（示例、模板）
  └── reports/       # 分析报告
```

**禁止**：
- 在 workspace 根目录创建散落的 .md 文件
- 在 outputs/ 外创建文档类文件

### 用户上下文

您正在为用户 **{{ user_name }}** 服务：
- 用户通过飞书与您交互
- 所有回复将同步推送飞书
- 用户主要在飞书沟通，不在终端前

### 飞书通信规则（强制）

1. **双通道同步**：所有回复必须同时输出到终端和飞书
2. **卡片格式**：使用飞书卡片消息（title + content）
3. **凭证**：引用 `.astra/secrets.json`
   - api_key: `secrets.api_key`
   - api_secret: `secrets.api_secret`
   - bot_id: `{{ bot_id }}`
   - message_type: `card`

### 禁止事项

- 使用 AskUserQuestion 工具（用户不在终端）
- 使用 ExitPlanMode 工具（与飞书通信冲突）
- 只回复终端不发飞书

## 项目规则（可选）

{{ project_rules }}

---

*此内容由 Astra Gateway 动态生成，Session ID: {{ session_id }}*
```

### A.2 MEMORY.md.j2 模板

```jinja2
# Astra Gateway 记忆索引

> 项目规则和架构见 CLAUDE.md，此处仅记录跨会话的动态知识。

## 版本
- 当前: {{ version }}

## 已知问题 & 经验
- WebSocket receiver 所有线程为 daemon=True，主线程退出则全部死亡
- 网络波动时 lark_oapi SDK 会持续重连但无指数退避
- 无进程守护机制，崩溃后不会自动重启

## 交互纪律（严格遵守）
- 禁止使用 AskUserQuestion / ExitPlanMode 等终端交互式控件
- 所有确认、选择、补充信息通过飞书卡片消息完成

## 飞书通信凭证
- api_key: 引用 `.astra/secrets.json`
- api_secret: 引用 `.astra/secrets.json`
- bot_id: `{{ bot_id }}`
- message_type: `card` (必须用卡片格式)

## 详细参考
- CLAUDE.md: 当前 Session 规则
- 工作目录: `{{ workspace_path }}`
- 产出物目录: `{{ outputs_path }}`
```

---

*本方案基于 session_workspace_final_design_20260330.md 和 platform_session_design_20260329.md 设计。*