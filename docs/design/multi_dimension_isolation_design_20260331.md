---
title: Astra Gateway 多维度隔离设计方案
source: docs/design/multi_dimension_isolation_design_20260331.md
type: design
status: active
version: "2.0"
created: 2026-03-31
updated: 2026-03-31
owner: astra
project: astra_gateway
supersedes:
  - session_workspace_revised_design_20260330.md
  - deep_isolation_final_design_20260330.md
  - consumer_guidance_design_20260330.md (部分整合)
changelog:
  - version: "2.0"
    date: 2026-03-31
    changes:
      - 整合 consumer_guidance_design 核心内容（ConsumerAdapter 接口、模板管理、Consumer 差异化策略）
      - 新增用户身份模型（AstraUser 表 + 组织架构预留）
      - 新增 user_id 获取链路设计
      - 新增 Bash 命令审计 Hook（安全增强）
      - 修复 Hooks 多 Session 适配矛盾（基于 cwd 动态推导）
      - 新增 Session 生命周期与工作区操作映射
      - Phase 1 范围调整为 Layer 2+3+4（Layer 1 延后）
      - 统一 GatewaySession 字段定义
  - version: "1.0"
    date: 2026-03-31
    changes:
      - 初始版本，整合行为隔离+资源隔离，四层模型
review_cycle: quarterly
---

# Astra Gateway 多维度隔离设计方案 v2.0

> **整合说明**：本文档是 Astra Gateway 开放给用户使用的隔离方案权威文档。整合了行为隔离、资源隔离、Consumer 引导三个子方案。

---

## 1. 问题总览

### 1.1 两类隔离问题

| 维度 | 问题 | 影响 |
|------|------|------|
| **行为隔离** | Consumer 是自主智能体，不会被动遵守规则 | 文档可能写到任意位置，行为不可控 |
| **资源隔离** | 多用户共享浏览器、剪贴板、系统资源 | 用户A和B同时请求会冲突 |

### 1.2 当前架构矛盾

| 资源类型 | 冲突场景 | 当前处理 | 问题 |
|----------|----------|----------|------|
| **浏览器窗口** | 用户A/B同时需要 Claude Code | 进程级单例锁 `fcntl.flock` | 只第一个用户能获得窗口 |
| **剪贴板** | 并发注入时内容覆盖 | 无锁保护 | 消息可能注入到错误会话 |
| **工作区目录** | 所有用户共享根目录 | 无隔离 | 文件可能被其他用户读写 |
| **Consumer 行为** | AI 不遵守目录规则 | 声明式规则无强制 | 文档写到错误位置 |

### 1.3 安全风险矩阵

| 风险等级 | 当前架构 | Phase 1 | Phase 2 | Phase 3 |
|----------|----------|---------|---------|---------| 
| CRITICAL | 2 | 0 | 0 | 0 |
| HIGH | 2 | 1 | 1 | 1 |
| MEDIUM | 1 | 2 | 1 | 2 |

---

## 2. 用户身份模型

### 2.1 AstraUser 模型

```python
# src/models/astra_user.py

class AstraUser(Base):
    """用户模型 — 平台用户的一等公民表示"""
    __tablename__ = 'astra_users'

    # ---- 身份标识 ----
    user_id = Column(String(64), primary_key=True)        # 飞书 open_id
    tenant_key = Column(String(64), nullable=True, index=True)  # 飞书租户标识
    name = Column(String(128), nullable=True)              # 用户名称
    avatar_url = Column(String(512), nullable=True)        # 头像 URL
    email = Column(String(256), nullable=True)             # 邮箱（可选）

    # ---- 配额与分层 ----
    tier = Column(String(16), server_default='free', nullable=False)  # free/pro/team/enterprise
    max_sessions = Column(Integer, server_default='10', nullable=False)
    max_storage_mb = Column(Integer, server_default='5120', nullable=False)  # 5GB 默认

    # ---- 用户偏好 ----
    config = Column(JSON, server_default='{}')             # 用户偏好配置

    # ---- 组织架构预留 ----
    org_id = Column(String(64), nullable=True, index=True)      # 所属组织 ID（预留）
    department_id = Column(String(64), nullable=True)           # 部门 ID（预留）
    role = Column(String(32), nullable=True)                    # 组织角色（预留）

    # ---- 状态与审计 ----
    status = Column(String(16), server_default='active', nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    last_active_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    # ---- 索引 ----
    # idx_user_tenant: (tenant_key)
    # idx_user_org: (org_id)
    # idx_user_status: (status)
```

### 2.2 组织架构预留模型

> 以下模型在 Phase 1 不实现，仅创建表结构预留，供未来权限管理框架使用。

```python
# src/models/organization.py（预留）

class Organization(Base):
    """组织模型 — 企业/团队级别的租户隔离"""
    __tablename__ = 'organizations'

    org_id = Column(String(64), primary_key=True)
    name = Column(String(256), nullable=False)
    tenant_key = Column(String(64), nullable=True, index=True)  # 飞书租户
    tier = Column(String(16), server_default='free')             # 组织级别
    config = Column(JSON, server_default='{}')                   # 组织配置
    status = Column(String(16), server_default='active')
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class OrgMember(Base):
    """组织成员关系（预留）"""
    __tablename__ = 'org_members'

    id = Column(Integer, primary_key=True)
    org_id = Column(String(64), nullable=False, index=True)     # FK → organizations
    user_id = Column(String(64), nullable=False, index=True)    # FK → astra_users
    role = Column(String(32), server_default='member')          # owner/admin/member
    permissions = Column(JSON, server_default='{}')             # 细粒度权限（预留）
    status = Column(String(16), server_default='active')
    joined_at = Column(DateTime, server_default=func.now())

    # unique(org_id, user_id)
```

### 2.3 user_id 获取链路

```
飞书 WebSocket 消息到达
    │
    ▼
websocket_client.py 解析 event
    │ event.sender.sender_id.open_id → user_id
    │ event.sender.sender_id.union_id → 备选
    │ sender_name 从 event 或 ChatMember 获取
    │
    ▼
UserService.get_or_create(user_id, name, tenant_key)
    │ 首次出现 → 自动创建 AstraUser 记录
    │ 已存在 → 更新 last_active_at
    │
    ▼
SessionStore.create_or_update(bot_id, chat_id, user_id, ...)
    │ GatewaySession.user_id = user_id
    │
    ▼
WorkspaceManager.create_workspace(user_id, session_id, ...)
    │ 创建 data/workspaces/{user_id}/{session_id}/
    │
    ▼
用户级隔离生效
```

### 2.4 UserService 核心接口

```python
# src/services/user_service.py

class UserService:
    """用户管理服务"""

    def get_or_create(
        self,
        user_id: str,
        name: str = None,
        tenant_key: str = None,
    ) -> AstraUser:
        """获取或创建用户，飞书消息到达时自动调用"""

    def get_user(self, user_id: str) -> Optional[AstraUser]:
        """获取用户信息"""

    def check_quota(self, user_id: str, resource: str) -> bool:
        """检查用户配额
        
        resource: 'sessions' | 'storage'
        """

    def update_config(self, user_id: str, config: dict) -> None:
        """更新用户偏好配置"""

    def list_users(
        self,
        tenant_key: str = None,
        status: str = 'active',
    ) -> list[AstraUser]:
        """列出用户（支持按租户筛选）"""
```

---

## 3. 隔离体系架构

### 3.1 四层隔离模型

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Astra Gateway 隔离体系                               │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Layer 4: 用户隔离（User Isolation）                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  {user_id}/ 目录隔离                                                 │   │
│  │  - 用户 A 和 B 的文件完全隔离                                        │   │
│  │  - AstraUser 表管理用户身份和配额                                    │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  Layer 3: 会话隔离（Session Isolation）                                     │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  {session_id}/ 目录隔离                                              │   │
│  │  - 每个会话独立工作区                                                │   │
│  │  - Claude cwd 设置为 workspace/                                     │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  Layer 2: 行为约束（Behavior Constraint）                                   │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  CLAUDE.md 引导 + Hooks 强制执行                                     │   │
│  │  - 声明式规则定义期望行为                                            │   │
│  │  - PreToolUse 验证路径，违规阻止                                     │   │
│  │  - PreToolUse Bash 审计，跨目录访问阻止                              │   │
│  │  - PostToolUse 自动飞书同步                                          │   │
│  │  - Consumer 差异化适配（Claude Code / Cursor / 其他）                │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  Layer 1: 资源调度（Resource Scheduling）— 延后实施                         │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  浏览器池 + 注入队列（Phase 1 暂不实施）                             │   │
│  │  - 当前 <5 用户，浏览器冲突概率低                                    │   │
│  │  - Phase 2 容器化后自然解决，Layer 1 将被替代                        │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 3.2 各层职责与实施优先级

| 层级 | 职责 | 实现方式 | Phase 1 实施 |
|------|------|----------|-------------|
| Layer 4 | 用户级数据隔离 | AstraUser + 用户目录 | ✅ 实施 |
| Layer 3 | 会话级文件隔离 | 目录结构 + Claude cwd | ✅ 实施 |
| Layer 2 | 约束 AI 行为 | CLAUDE.md + Hooks + Bash审计 | ✅ 实施 |
| Layer 1 | 解决资源冲突 | ResourceScheduler + InjectionQueue | ❌ 延后 |

**Layer 1 延后原因**：

1. 当前用户数 <5，浏览器冲突概率低
2. Layer 1 的 BrowserPool/InjectionQueue 在 Phase 2 容器化后全部废弃，投入产出比低
3. Layer 2+3+4 是长期价值——无论哪个 Phase 都需要
4. 如果后续用户增多但 Phase 2 还没上，再补 Layer 1 不晚

**Layer 1 与 Phase 2 的关系**：

| Layer 1 组件 | Phase 1 作用 | Phase 2 后 |
|-------------|-------------|------------|
| BrowserPool | 管理共享浏览器实例 | ❌ 废弃 — 每容器独立浏览器 |
| InjectionQueue | 剪贴板注入串行化 | ❌ 废弃 — RPA 改 API 调用 |
| ResourceAllocation 表 | 资源分配状态追踪 | 🔄 可复用为容器分配记录 |

---

## 4. 目录结构

```
data/workspaces/
  {user_id}/                        # Layer 4: 用户隔离
    gw_sess_{uuid}/                 # Layer 3: Session 隔离
      .astra/                       # 平台元数据
        session.json                # Session 元数据
        secrets.enc.json            # API 凭证（加密存储）
      outputs/                      # 产出物目录（Layer 2 强制写入）
        docs/
          reports/                  # 分析报告
          design/                   # 设计文档
        code/                       # 代码片段
        assets/                     # 资源文件
      attachments/                  # 用户上传附件
      workspace/                    # Layer 3: Claude cwd
        CLAUDE.md                   # Layer 2: Session 引导文件（动态生成）
        memory/
          MEMORY.md                 # Session 记忆文件
```

---

## 5. 数据模型变更

### 5.1 GatewaySession 扩展字段（统一定义）

```python
class GatewaySession(Base):
    # === 现有字段（保留）===
    id = Column(Integer, primary_key=True)
    session_id = Column(String(64), unique=True, nullable=False, index=True)
    bot_id = Column(String(64), nullable=False, index=True)
    channel_code = Column(Integer, nullable=False)
    chat_id = Column(String(128), nullable=True, index=True)
    chat_type = Column(String(32), nullable=True)
    consumer_id = Column(String(64), nullable=True, index=True)
    consumer_session_id = Column(String(128), nullable=True)
    pid = Column(Integer, nullable=True, index=True)
    process_name = Column(String(64), nullable=True)
    last_heartbeat = Column(DateTime, server_default=func.now(), nullable=True)
    status = Column(String(16), server_default='active', nullable=False, index=True)
    ttl_minutes = Column(Integer, server_default='60', nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=True)
    last_active_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=True)

    # === Phase 1 新增字段 ===
    user_id = Column(String(64), nullable=True, index=True)       # FK → astra_users（nullable 兼容旧数据）
    user_name = Column(String(128), nullable=True)                 # 冗余存储，减少 JOIN
    project_name = Column(String(128), nullable=True)              # 语义化项目名
    workspace_path = Column(String(512), nullable=True)            # 工作区路径
    outputs_path = Column(String(512), nullable=True)              # 产出物路径
    workspace_status = Column(String(16), server_default='pending') # pending/active/archived
```

**字段说明**：

| 字段 | Phase | 说明 |
|------|-------|------|
| `user_id` | Phase 1 | 引用 AstraUser.user_id，nullable 兼容旧 Session |
| `user_name` | Phase 1 | 冗余存储避免 JOIN，从 AstraUser 同步 |
| `project_name` | Phase 1 | 语义化名称，如"需求分析"，可从消息首句自动生成 |
| `workspace_path` | Phase 1 | 绝对路径，支持未来工作区根目录迁移 |
| `outputs_path` | Phase 1 | 产出物路径 |
| `workspace_status` | Phase 1 | pending→active→archived 生命周期 |

**v1.0 中设计但 Phase 1 不实施的字段**（移至 Layer 1 或 Phase 2）：

| 字段 | 延后原因 |
|------|----------|
| `claude_md_path` | 可从 workspace_path 推导，无需存储 |
| `browser_instance` | Layer 1 延后 |
| `resource_allocation_id` | Layer 1 延后 |

### 5.2 Alembic 迁移计划

```python
# alembic/versions/xxx_add_isolation_fields.py

def upgrade():
    # 1. 新建 astra_users 表
    op.create_table('astra_users', ...)

    # 2. 新建组织架构预留表（空表）
    op.create_table('organizations', ...)
    op.create_table('org_members', ...)

    # 3. GatewaySession 新增字段
    op.add_column('gateway_sessions', sa.Column('user_id', sa.String(64), nullable=True))
    op.add_column('gateway_sessions', sa.Column('user_name', sa.String(128), nullable=True))
    op.add_column('gateway_sessions', sa.Column('project_name', sa.String(128), nullable=True))
    op.add_column('gateway_sessions', sa.Column('workspace_path', sa.String(512), nullable=True))
    op.add_column('gateway_sessions', sa.Column('outputs_path', sa.String(512), nullable=True))
    op.add_column('gateway_sessions', sa.Column('workspace_status', sa.String(16),
                                                 server_default='pending', nullable=True))
    op.create_index('idx_gw_session_user', 'gateway_sessions', ['user_id'])

def downgrade():
    op.drop_index('idx_gw_session_user')
    op.drop_column('gateway_sessions', 'workspace_status')
    op.drop_column('gateway_sessions', 'outputs_path')
    op.drop_column('gateway_sessions', 'workspace_path')
    op.drop_column('gateway_sessions', 'project_name')
    op.drop_column('gateway_sessions', 'user_name')
    op.drop_column('gateway_sessions', 'user_id')
    op.drop_table('org_members')
    op.drop_table('organizations')
    op.drop_table('astra_users')
```

---

## 6. Layer 2：行为约束实现

### 6.1 Consumer 差异化策略

| Consumer | 配置文件 | 注入方式 | Hooks 支持 | Resume | 记忆机制 | Phase 1 优先级 |
|----------|----------|----------|------------|--------|----------|---------------|
| **Claude Code** | `CLAUDE.md` | cwd 加载 | ✅ Pre/Post | ✅ | `MEMORY.md` | **P0（首先适配）** |
| Cursor | `.cursorrules` | cwd 加载 | ❌ 无 | ❌ | 无 | P2 |
| Antigravity | 待调研 | 待调研 | 待调研 | 待调研 | 待调研 | P3 |

### 6.2 ConsumerAdapter 接口

```python
# src/services/consumer_adapter.py

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional


class ConsumerAdapter(ABC):
    """消费者适配器基类 — 为不同 Consumer 提供差异化的工作区配置"""

    @abstractmethod
    def render_guidance(
        self,
        session_id: str,
        user_id: str,
        user_name: str,
        project_name: str,
        workspace_path: Path,
        outputs_path: Path,
        bot_id: str,
        created_at: str,
        current_task: str = "",
    ) -> str:
        """渲染消费者专属引导内容

        Returns:
            渲染后的引导内容文本（如 CLAUDE.md 内容）
        """

    @abstractmethod
    def setup_workspace(
        self,
        session_dir: Path,
        guidance_content: str,
    ) -> None:
        """将引导内容写入工作区

        - Claude Code: 写入 workspace/CLAUDE.md + workspace/memory/MEMORY.md
        - Cursor: 写入 workspace/.cursorrules
        """

    @abstractmethod
    def get_guidance_filename(self) -> str:
        """返回引导文件名（如 'CLAUDE.md'、'.cursorrules'）"""
```

### 6.3 ClaudeCodeAdapter 实现

```python
# src/services/adapters/claude_code_adapter.py

from jinja2 import Environment, FileSystemLoader

class ClaudeCodeAdapter(ConsumerAdapter):
    """Claude Code 适配器"""

    TEMPLATE_DIR = Path("configs/workspace_templates/claude_code")

    def render_guidance(self, **kwargs) -> str:
        """渲染 CLAUDE.md"""
        env = Environment(
            loader=FileSystemLoader(str(self.TEMPLATE_DIR)),
            keep_trailing_newline=True,
        )
        template = env.get_template("CLAUDE.md.j2")
        return template.render(**kwargs)

    def setup_workspace(self, session_dir: Path, guidance_content: str) -> None:
        """设置 Claude Code 工作区"""
        work_dir = session_dir / "workspace"
        work_dir.mkdir(parents=True, exist_ok=True)

        # 1. 写入 CLAUDE.md
        (work_dir / "CLAUDE.md").write_text(guidance_content)

        # 2. 创建 memory 目录和初始 MEMORY.md
        memory_dir = work_dir / "memory"
        memory_dir.mkdir(exist_ok=True)
        memory_md = self._render_initial_memory(**kwargs)
        (memory_dir / "MEMORY.md").write_text(memory_md)

    def get_guidance_filename(self) -> str:
        return "CLAUDE.md"
```

### 6.4 模板文件管理

```
configs/workspace_templates/
  claude_code/
    CLAUDE.md.j2           # Claude Code 引导模板
    MEMORY.md.j2           # 记忆文件模板
  cursor/
    .cursorrules.j2        # Cursor 规则模板（Phase 1 不实施）
```

### 6.5 Session 级 CLAUDE.md 模板

```markdown
# Astra Session: {{ session_id }}

> 这是 Astra Gateway 为您创建的 Session 工作区。请遵守以下规则。

## Session 信息
- **Session ID**: `{{ session_id }}`
- **项目名称**: {{ project_name }}
- **用户**: {{ user_name }}（{{ user_id }}）
- **Bot**: {{ bot_id }}
- **创建时间**: {{ created_at }}

## 工作区路径
- **工作目录**: `{{ workspace_path }}`
- **产出物目录**: `{{ outputs_path }}`

---

## 核心规则（强制遵守）

### 产出物归档规则
1. **所有文档必须写入 `outputs/docs/` 目录**
   - 报告类: `outputs/docs/reports/{主题}_{YYYYMMDD}.md`
   - 设计类: `outputs/docs/design/{主题}_{YYYYMMDD}.md`

2. **所有代码片段写入 `outputs/code/` 目录**

3. **禁止在 workspace/ 根目录创建散落文件**

### 飞书通信规则（强制）
- **双通道同步**: 所有回复必须同时发送飞书卡片消息
- **凭证位置**: `.astra/secrets.enc.json`（自动加载，切勿硬编码）
- **禁止**: AskUserQuestion / ExitPlanMode 等终端交互控件

### 安全边界（强制）
- **禁止访问其他用户目录**: 不得读取或写入当前 Session 工作区之外的任何路径
- **禁止访问 .astra/ 目录**: 平台元数据目录，不得修改

### 用户确认规则
- 排查问题时不修改代码，先飞书发问题描述和方案
- 功能/服务要有验证结果确认

---

## 当前任务

{{ current_task }}
```

### 6.6 Hooks 强制执行

#### 6.6.1 Hooks 多 Session 适配原则

**关键设计**：Hooks 配置在 `~/.claude/settings.json` 全局生效，但 Hook 脚本通过 Claude 进程的 `cwd` 动态推导 Session 上下文，无需硬编码路径。

```bash
# 所有 Hook 脚本的公共头部 — 从 cwd 推导 Session 路径
WORKSPACE_DIR=$(pwd)                                     # Claude cwd = workspace/
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"                # Session 根目录
OUTPUTS_DIR="$SESSION_DIR/outputs"                       # 产出物目录
ASTRA_DIR="$SESSION_DIR/.astra"                          # 平台元数据
USER_DIR="$(dirname "$SESSION_DIR")"                     # 用户目录
```

#### 6.6.2 PreToolUse Hook：路径验证

```bash
#!/bin/bash
# ~/.claude/hooks/validate_output_path.sh
# 拦截 Write/Edit 工具，阻止违规路径

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // empty')

# 仅检查 Write/Edit 工具
if [[ "$TOOL_NAME" != "Write" && "$TOOL_NAME" != "Edit" && "$TOOL_NAME" != "MultiEdit" ]]; then
    echo '{}'
    exit 0
fi

# 从 cwd 推导 Session 上下文
WORKSPACE_DIR=$(pwd)
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"

# 检查 .md 文件是否在允许目录
if [[ "$FILE_PATH" == *.md ]]; then
    BASENAME=$(basename "$FILE_PATH")
    
    # 白名单例外
    if [[ "$BASENAME" == "CLAUDE.md" || "$BASENAME" == "README.md" || "$BASENAME" == "MEMORY.md" ]]; then
        echo '{}'
        exit 0
    fi
    
    # 解析为绝对路径
    if [[ "$FILE_PATH" != /* ]]; then
        FILE_PATH="$WORKSPACE_DIR/$FILE_PATH"
    fi
    FILE_PATH=$(realpath -m "$FILE_PATH" 2>/dev/null || echo "$FILE_PATH")
    
    # 允许的目录
    if [[ "$FILE_PATH" == "$SESSION_DIR/outputs/"* || "$FILE_PATH" == "$WORKSPACE_DIR/memory/"* ]]; then
        echo '{}'
        exit 0
    fi

    echo '{"decision": "block", "reason": "⛔ .md 文件必须写入 outputs/docs/ 目录。当前路径被阻止。"}'
    exit 2
fi

echo '{}'
exit 0
```

#### 6.6.3 PreToolUse Hook：Bash 命令审计

```bash
#!/bin/bash
# ~/.claude/hooks/audit_bash_command.sh
# 审计 Bash 执行命令，阻止跨 Session 目录访问

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')

if [[ "$TOOL_NAME" != "Bash" ]]; then
    echo '{}'
    exit 0
fi

COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // empty')

# 从 cwd 推导 Session 上下文
WORKSPACE_DIR=$(pwd)
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"
USER_DIR="$(dirname "$SESSION_DIR")"
WORKSPACES_ROOT="$(dirname "$USER_DIR")"

# 检测跨 Session 目录访问
# 检查命令是否引用了 workspaces 根目录下的其他用户或 Session
if echo "$COMMAND" | grep -qE "(${WORKSPACES_ROOT}/[^/]+/[^/]+)" 2>/dev/null; then
    # 提取引用的路径
    REFERENCED_PATH=$(echo "$COMMAND" | grep -oE "${WORKSPACES_ROOT}/[^/]+/[^/ ]+" | head -1)
    
    # 如果引用的不是当前 Session 目录，阻止
    if [[ "$REFERENCED_PATH" != "$SESSION_DIR"* ]]; then
        echo '{"decision": "block", "reason": "⛔ 安全违规：禁止访问其他 Session 的工作区目录。"}'
        exit 2
    fi
fi

# 检测绝对路径逃逸（访问 /data/workspaces/ 下非当前 Session 的路径）
if echo "$COMMAND" | grep -qE "data/workspaces/" 2>/dev/null; then
    if ! echo "$COMMAND" | grep -q "$SESSION_DIR" 2>/dev/null; then
        echo '{"decision": "block", "reason": "⛔ 安全违规：禁止访问其他用户的工作区。"}'
        exit 2
    fi
fi

echo '{}'
exit 0
```

#### 6.6.4 PostToolUse Hook：飞书同步

```bash
#!/bin/bash
# ~/.claude/hooks/sync_to_feishu.sh
# 文档创建后自动推送飞书

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // empty')

if [[ "$TOOL_NAME" != "Write" ]]; then
    exit 0
fi

# 从 cwd 推导 Session 上下文
WORKSPACE_DIR=$(pwd)
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"

if [[ "$FILE_PATH" == *outputs/docs/*.md ]]; then
    python3 ~/.claude/scripts/publish_doc.py "$FILE_PATH" "$SESSION_DIR/.astra/session.json"
fi

exit 0
```

#### 6.6.5 Hooks 配置

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/validate_output_path.sh"
          }
        ]
      },
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/audit_bash_command.sh"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/sync_to_feishu.sh"
          }
        ]
      }
    ]
  }
}
```

---

## 7. Layer 3 & 4：目录隔离实现

### 7.1 WorkspaceManager 服务

```python
# src/services/workspace_manager.py

import os
import re
import json
import shlex
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

SESSION_ID_PATTERN = re.compile(r'^gw_sess_[0-9a-f]{32}$')
USER_ID_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')

@dataclass(frozen=True)
class WorkspaceInfo:
    workspace_path: str        # Claude cwd 路径
    outputs_path: str          # 产出物路径
    session_dir: str           # Session 根目录


class WorkspaceManager:
    """工作区管理器 — 创建和管理用户/会话目录"""

    def __init__(self, root: Path, template_dir: Path):
        self._root = root
        self._template_dir = template_dir
        self._root.mkdir(parents=True, exist_ok=True)

    def create_workspace(
        self,
        user_id: str,
        session_id: str,
        project_name: str = None,
        consumer_adapter=None,
        guidance_kwargs: dict = None,
    ) -> WorkspaceInfo:
        """创建用户级 + 会话级目录结构"""

        # 1. 验证格式
        if not USER_ID_PATTERN.match(user_id):
            raise ValueError(f"Invalid user_id format: {user_id}")
        if not SESSION_ID_PATTERN.match(session_id):
            raise ValueError(f"Invalid session_id format: {session_id}")

        # 2. 检查配额（通过 UserService）
        # UserService.check_quota(user_id, 'sessions') — 由调用方负责

        # 3. Layer 4: 用户目录
        user_dir = self._root / user_id
        user_dir.mkdir(mode=0o700, exist_ok=True)

        # 4. Layer 3: 会话目录
        session_dir = user_dir / session_id
        session_dir.mkdir(mode=0o700, exist_ok=True)

        # 5. 创建子目录
        (session_dir / ".astra").mkdir(exist_ok=True)
        (session_dir / "outputs" / "docs" / "reports").mkdir(parents=True, exist_ok=True)
        (session_dir / "outputs" / "docs" / "design").mkdir(parents=True, exist_ok=True)
        (session_dir / "outputs" / "code").mkdir(parents=True, exist_ok=True)
        (session_dir / "outputs" / "assets").mkdir(parents=True, exist_ok=True)
        (session_dir / "attachments").mkdir(exist_ok=True)
        (session_dir / "workspace" / "memory").mkdir(parents=True, exist_ok=True)

        # 6. 写入元数据
        self._write_session_json(session_dir, session_id, user_id, project_name)
        self._write_secrets(session_dir)

        # 7. 写入引导文件（通过 ConsumerAdapter）
        if consumer_adapter and guidance_kwargs:
            content = consumer_adapter.render_guidance(**guidance_kwargs)
            consumer_adapter.setup_workspace(session_dir, content)

        return WorkspaceInfo(
            workspace_path=str(session_dir / "workspace"),
            outputs_path=str(session_dir / "outputs"),
            session_dir=str(session_dir),
        )

    def refresh_workspace(
        self,
        session_dir: Path,
        consumer_adapter=None,
        guidance_kwargs: dict = None,
    ) -> None:
        """Session 恢复时刷新工作区（更新 CLAUDE.md、secrets）"""
        self._write_secrets(session_dir)
        if consumer_adapter and guidance_kwargs:
            content = consumer_adapter.render_guidance(**guidance_kwargs)
            consumer_adapter.setup_workspace(session_dir, content)

    def archive_workspace(self, session_dir: Path) -> None:
        """归档工作区"""
        archived_root = self._root.parent / "workspaces_archived"
        archived_root.mkdir(exist_ok=True)
        target = archived_root / session_dir.name
        session_dir.rename(target)

    def validate_integrity(self, workspace: Path) -> bool:
        """验证无逃逸符号链接"""
        root = workspace.resolve()
        for item in workspace.rglob('*'):
            if item.is_symlink():
                target = item.resolve()
                try:
                    target.relative_to(root)
                except ValueError:
                    return False
        return True

    def _write_session_json(self, session_dir, session_id, user_id, project_name):
        meta = {
            "session_id": session_id,
            "user_id": user_id,
            "project_name": project_name or "",
            "created_at": datetime.now().isoformat(),
            "status": "active",
        }
        (session_dir / ".astra" / "session.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False)
        )

    def _write_secrets(self, session_dir):
        """写入加密的凭证文件"""
        from src.utils.crypto import encrypt_value
        secrets = {
            "api_key": encrypt_value(os.environ.get("FEISHU_API_KEY", "")),
            "api_secret": encrypt_value(os.environ.get("FEISHU_API_SECRET", "")),
        }
        (session_dir / ".astra" / "secrets.enc.json").write_text(
            json.dumps(secrets, indent=2)
        )
```

### 7.2 安全命令构建

```python
# src/processors/claude_code/locator.py 改造

import shlex
from pathlib import Path

def build_start_command(workspace: Path) -> str:
    """安全构建 Claude 启动命令"""
    workspace = workspace.resolve()
    safe_path = shlex.quote(str(workspace))
    return f"cd {safe_path} && claude --dangerously-skip-permissions"

def build_resume_command(workspace: Path, consumer_session_id: str) -> str:
    """安全构建 Claude 恢复命令"""
    workspace = workspace.resolve()
    safe_path = shlex.quote(str(workspace))
    safe_session = shlex.quote(consumer_session_id)
    return f"cd {safe_path} && claude --resume {safe_session} --dangerously-skip-permissions"
```

---

## 8. Session 生命周期

### 8.1 状态与工作区操作映射

```
Session 状态               workspace_status    工作区操作
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
消息到达                    pending           → SessionStore.create_or_update()
                                               UserService.get_or_create(user_id)

工作区创建                  active            → WorkspaceManager.create_workspace()
                                               ├── 创建目录结构
                                               ├── ConsumerAdapter.render_guidance()
                                               ├── ConsumerAdapter.setup_workspace()
                                               ├── 写入 session.json
                                               └── 写入 secrets.enc.json

Claude 运行中              active            → Claude cwd = workspace/
                                               ├── Claude 读写 workspace/
                                               ├── 产出写入 outputs/
                                               ├── Hooks 实时验证
                                               └── PostToolUse 飞书同步

空闲超时                    active            → SessionStore.mark_idle()
                                               保留工作区，等待恢复

Session 恢复               active            → WorkspaceManager.refresh_workspace()
                                               ├── 更新 CLAUDE.md
                                               ├── 刷新 secrets.enc.json
                                               └── cd workspace/ && claude --resume

Session 关闭               archived          → WorkspaceManager.archive_workspace()
                                               ├── 产出物推送飞书
                                               └── 移至 workspaces_archived/

过期清理（30天后）          deleted           → WorkspaceManager.cleanup()
                                               └── 安全删除归档工作区
```

### 8.2 SessionOrchestrator 集成

```python
# Session 创建时的完整流程（伪代码）

async def on_message_received(message: UnifiedMessage, bot_id: str):
    # 1. 用户管理
    user = user_service.get_or_create(
        user_id=message.sender_id,
        name=message.sender_name,
        tenant_key=message.tenant_key,
    )
    
    # 2. 配额检查
    if not user_service.check_quota(user.user_id, 'sessions'):
        await notify_quota_exceeded(message)
        return

    # 3. Session 管理
    session = session_store.create_or_update(
        bot_id=bot_id,
        chat_id=message.chat_id,
        user_id=user.user_id,
        user_name=user.name,
        channel_code=message.channel_code,
        chat_type=message.chat_type,
    )

    # 4. 工作区创建（首次）
    if not session.workspace_path:
        adapter = ClaudeCodeAdapter()
        info = workspace_manager.create_workspace(
            user_id=user.user_id,
            session_id=session.session_id,
            project_name=auto_generate_project_name(message.text),
            consumer_adapter=adapter,
            guidance_kwargs={
                "session_id": session.session_id,
                "user_id": user.user_id,
                "user_name": user.name,
                "project_name": session.project_name,
                "workspace_path": ...,
                "outputs_path": ...,
                "bot_id": bot_id,
                "created_at": session.created_at.isoformat(),
                "current_task": message.text,
            },
        )
        session.workspace_path = info.workspace_path
        session.outputs_path = info.outputs_path
        session.workspace_status = 'active'

    # 5. 启动 Claude Code
    start_cmd = build_start_command(Path(session.workspace_path))
    ...
```

---

## 9. 安全措施

### 9.1 Phase 1 安全防线

| 防线 | 机制 | 可防范 | 局限 |
|------|------|--------|------|
| Claude cwd | 进程工作目录限制 | Claude 默认只看到当前 workspace/ | 不阻止绝对路径访问 |
| CLAUDE.md 规则 | 声明式引导 | Claude 主动遵守时有效 | 软约束，无法强制 |
| Write/Edit Hook | PreToolUse 验证路径 | 违规文件写入被阻止 | 不覆盖 Bash 写入 |
| **Bash 审计 Hook** | PreToolUse 审计命令 | 跨 Session 目录访问被阻止 | 命令混淆可能绕过 |
| secrets 加密 | crypto.py 加密存储 | 明文凭证不暴露 | Claude 可执行解密脚本 |
| 符号链接检测 | 启动时验证 | 逃逸 symlink 被检测 | 运行时创建的 symlink 需定期检查 |

### 9.2 凭证安全存储

```python
# secrets 使用 src/utils/crypto.py 加密
from src.utils.crypto import encrypt_value, decrypt_value

# 写入时加密
secrets = {
    "api_key": encrypt_value(os.environ.get("FEISHU_API_KEY", "")),
    "api_secret": encrypt_value(os.environ.get("FEISHU_API_SECRET", "")),
}

# CLAUDE.md 中指引 Claude 通过 Gateway API 获取凭证（而非直接读文件）
# "凭证通过 Gateway API 自动注入，无需手动读取 .astra/ 目录"
```

### 9.3 输入验证

```python
import re

SESSION_ID_PATTERN = re.compile(r'^gw_sess_[0-9a-f]{32}$')
USER_ID_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')

def validate_session_id(session_id: str) -> bool:
    return bool(SESSION_ID_PATTERN.match(session_id))

def validate_user_id(user_id: str) -> bool:
    return bool(USER_ID_PATTERN.match(user_id))
```

---

## 10. 演进路线图

### 10.1 Phase 1：逻辑隔离（1-2周）

**目标**：Layer 2 + 3 + 4（行为约束 + 会话隔离 + 用户隔离）

```
Phase 1 实施：
├── 人员管理
│   ├── 创建 AstraUser 模型 + Alembic 迁移
│   ├── 创建 Organization / OrgMember 预留表（空结构）
│   ├── 实现 UserService（get_or_create, check_quota）
│   └── WebSocket 消息处理集成 user_id 获取
│
├── Layer 4: 用户隔离
│   ├── 实现 WorkspaceManager
│   ├── 用户级目录 {user_id}/
│   ├── 会话级目录 {session_id}/
│   └── 安全配置（shlex.quote, 符号链接检测）
│
├── Layer 3: 会话隔离
│   ├── GatewaySession 新增字段 + Alembic 迁移
│   ├── 修改 locator.py 使用 cd {workspace}
│   └── Session 恢复支持 workspace 刷新
│
├── Layer 2: 行为约束
│   ├── 创建 CLAUDE.md.j2 模板
│   ├── 实现 ConsumerAdapter + ClaudeCodeAdapter
│   ├── 创建 PreToolUse Hook（路径验证）
│   ├── 创建 PreToolUse Hook（Bash 审计）
│   ├── 创建 PostToolUse Hook（飞书同步）
│   └── 凭证加密存储（secrets.enc.json）
│
└── 集成测试
    ├── 新用户首次消息 → 自动创建用户 + Session + 工作区
    ├── Hook 路径验证 → 违规文件被阻止
    ├── Bash 审计 → 跨目录访问被阻止
    └── Session 恢复 → CLAUDE.md 刷新
```

**成本**：$15/月（共享资源池）

**适用规模**：<10 用户

### 10.2 Phase 2：容器隔离（1-2月）

**目标**：Docker Compose 服务栈（替代 Layer 1）

```yaml
# Docker Compose Session Stack
version: "3.8"
services:
  claude-code:
    image: astra-session:latest
    environment:
      - SESSION_ID=${SESSION_ID}
      - USER_ID=${USER_ID}
    volumes:
      - workspace:/workspace
    networks:
      - session_net
    deploy:
      resources:
        limits:
          cpus: '2'
          memory: 4G

  browser-rpa:
    image: browser-service:latest
    volumes:
      - workspace:/workspace
    networks:
      - session_net
    shm_size: '2gb'

volumes:
  workspace:

networks:
  session_net:
    driver: bridge
    internal: true
```

**成本**：$35/月/用户

**适用规模**：10-100 用户

### 10.3 Phase 3：云原生多租户（3-6月）

**目标**：K8s Namespace 隔离 + 弹性扩缩

**成本**：$20/月/活跃用户

**适用规模**：>100 用户

---

## 11. 验收标准

### Phase 1 验收

| 检查项 | 验收标准 | 验证方法 |
|--------|----------|----------|
| 用户自动创建 | 飞书消息到达时自动创建 AstraUser | 检查数据库记录 |
| 用户配额 | 超过 max_sessions 时阻止创建新 Session | 模拟超额 |
| 工作区目录 | `data/workspaces/{user_id}/{session_id}/` 结构正确 | 检查文件系统 |
| CLAUDE.md 动态生成 | 包含 Session 信息和输出路径 | 检查文件内容 |
| Claude cwd 设置 | 进程工作目录为 workspace/ | `ps aux \| grep claude` |
| Hook 路径验证 | 违规 .md 路径被阻止 | 尝试创建违规文件 |
| Bash 审计 | 跨 Session 目录访问被阻止 | 尝试 `cat /data/workspaces/other_user/...` |
| 凭证安全 | secrets.enc.json 加密存储 | 检查文件内容 |
| 产出物归档 | 文档在 outputs/docs/ | 检查文件位置 |
| Session 恢复 | CLAUDE.md 刷新，cwd 正确 | 恢复后检查 |

---

## 12. 定价分层建议

| 层级 | 月费 | 隔离级别 | 配额 | 目标用户 |
|------|------|----------|------|----------|
| Free | $0 | Phase 1 逻辑隔离 | 3 Session / 1GB 存储 | 尝试用户 |
| Pro | $20 | Phase 2 容器隔离 | 10 Session / 5GB 存储 | 个人开发者 |
| Team | $99/用户 | Phase 3 网络隔离 | 50 Session / 20GB 存储 | 小团队 |
| Enterprise | 定制 | 物理隔离 | 不限 | 企业客户 |

---

## 附录 A：被整合文档

| 文档 | 整合内容 | 状态 |
|------|----------|------|
| `session_workspace_revised_design_20260330.md` | Layer 2 行为约束（CLAUDE.md + Hooks） | archived |
| `deep_isolation_final_design_20260330.md` | Layer 1 资源调度 + Layer 3/4 目录隔离 | archived |
| `consumer_guidance_design_20260330.md` | ConsumerAdapter 接口、模板管理、Consumer 差异化策略 | superseded-partial |

## 附录 B：相关分析文档

| 文档 | 类型 | 状态 |
|------|------|------|
| `container_isolation_analysis_20260330.md` | 技术分析（四种方案对比） | reference |
| `multi_tenant_isolation_security_assessment_20260330.md` | 安全风险评估 | active |
| `multi_tenant_isolation_analysis_20260330.md` | 成本与用户体验分析 | active |
| `hooks_enforcement_analysis_20260330.md` | Hooks 强制执行分析 | active |
| `isolation_design_review_20260331.md` | 综合评审报告 | active |

---

*本文档 v2.0 基于综合评审报告（isolation_design_review_20260331.md）的问题发现和决策反馈更新。核心变化：整合 Consumer 引导、新增用户身份模型、Bash 审计 Hook、Phase 1 范围调整为 Layer 2+3+4。*