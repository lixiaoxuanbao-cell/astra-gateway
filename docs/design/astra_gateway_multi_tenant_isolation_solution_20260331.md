---
title: Astra Gateway 多租户隔离及安全解决方案（完整版）
source: docs/design/astra_gateway_multi_tenant_isolation_solution_20260331.md
type: design
status: active
version: "2.0"
created: 2026-03-31
updated: 2026-03-31
owner: astra
project: astra_gateway
supersedes:
  - multi_dimension_isolation_design_20260331.md
  - session_workspace_revised_design_20260330.md
  - deep_isolation_final_design_20260330.md
  - consumer_guidance_design_20260330.md
---

# Astra Gateway 多租户隔离及安全解决方案

> 本文档是 Astra Gateway 开放给多用户使用的**唯一权威设计文档**，整合了行为隔离、资源隔离、用户身份、Consumer 引导四个子方案，可直接指导开发实施。

---

## 1. 背景与目标

### 1.1 问题描述

随着 Astra Gateway 向更多用户开放，当前架构面临严峻挑战：所有会话共享同一 OS 用户权限、工作区目录及浏览器实例。连接到 Gateway 的智能体（Consumer，如 Claude Code）具有高度自主权，带来严重的数据越权风险和资源争抢冲突。

| 维度 | 问题 | 影响 |
|------|------|------|
| **行为隔离** | Consumer 是自主智能体，不被动遵守规则 | 文档可能写到任意位置，行为不可控 |
| **资源隔离** | 多用户共享浏览器、剪贴板、系统资源 | 用户 A/B 同时请求会冲突 |

### 1.2 当前架构矛盾

| 资源类型 | 冲突场景 | 当前处理 | 问题 |
|----------|----------|----------|------|
| **浏览器窗口** | 用户 A/B 同时需要 Claude Code | 进程级单例锁 `fcntl.flock` | 只第一个用户能获得窗口 |
| **剪贴板** | 并发注入时内容覆盖 | 无锁保护 | 消息可能注入到错误会话 |
| **工作区目录** | 所有用户共享根目录 | 无隔离 | 文件可能被其他用户读写 |
| **Consumer 行为** | AI 不遵守目录规则 | 声明式规则无强制 | 文档写到错误位置 |

### 1.3 安全风险矩阵

| 风险等级 | 当前架构 | Phase 1 | Phase 2 | Phase 3 |
|----------|----------|---------|---------|---------| 
| CRITICAL | 2 | 0 | 0 | 0 |
| HIGH | 2 | 1 | 1 | 1 |
| MEDIUM | 1 | 2 | 1 | 2 |

### 1.4 核心目标

在不破坏智能体自主性的前提下，建立一套坚固的**多维度安全隔离机制**，确保多用户并发访问时数据绝对隔离、行为有效受控，并为未来向云原生演进提供清晰平滑的过渡路线。

Phase 1 聚焦于**逻辑层的安全防御**。

---

## 2. 隔离体系架构（四层模型）

```text
+-----------------------------------------------------------------------------+
|                         Astra Gateway 隔离体系                                |
+-----------------------------------------------------------------------------+
|                                                                               |
|  Layer 4: 用户隔离（User Isolation）                                          |
|  +-----------------------------------------------------------------------+   |
|  |  基于 AstraUser 表的身份验证与配额管理                                     |   |
|  |  文件系统层分配独立的 {user_id}/ 专属根目录                                |   |
|  +-----------------------------------------------------------------------+   |
|                                    |                                          |
|                                    v                                          |
|  Layer 3: 会话隔离（Session Isolation）                                       |
|  +-----------------------------------------------------------------------+   |
|  |  按 session_id 分配独立工作区目录，避免跨任务污染                           |   |
|  |  通过 cwd 限制 Consumer 初始视野                                          |   |
|  +-----------------------------------------------------------------------+   |
|                                    |                                          |
|                                    v                                          |
|  Layer 2: 行为约束（Behavior Constraint）                                     |
|  +-----------------------------------------------------------------------+   |
|  |  软约束：动态生成 CLAUDE.md 引导智能体行为                                 |   |
|  |  硬阻断：Bash/File 审计 Hooks，拦截越权及违规操作                          |   |
|  |  Consumer 差异化适配（Claude Code / Cursor / 其他）                        |   |
|  +-----------------------------------------------------------------------+   |
|                                    |                                          |
|                                    v                                          |
|  Layer 1: 资源调度（Resource Scheduling）-- [Phase 1 暂缓实施]                |
|  +-----------------------------------------------------------------------+   |
|  |  浏览器池 + 注入队列（当前用户 <5，冲突概率低）                             |   |
|  |  Phase 2 容器化后自然替代，投入产出比低                                    |   |
|  +-----------------------------------------------------------------------+   |
+-----------------------------------------------------------------------------+
```

### 2.1 各层职责与实施优先级

| 层级 | 职责 | 实现方式 | Phase 1 实施 |
|------|------|----------|-------------|
| Layer 4 | 用户级数据隔离 | AstraUser + 用户目录 | **实施** |
| Layer 3 | 会话级文件隔离 | 目录结构 + Claude cwd | **实施** |
| Layer 2 | 约束 AI 行为 | CLAUDE.md + Hooks + Bash 审计 | **实施** |
| Layer 1 | 解决资源冲突 | ResourceScheduler + InjectionQueue | 延后 |

### 2.2 Layer 1 延后原因与 Phase 2 关系

| Layer 1 组件 | Phase 1 作用 | Phase 2 后 |
|-------------|-------------|------------|
| BrowserPool | 管理共享浏览器实例 | **废弃** -- 每容器独立浏览器 |
| InjectionQueue | 剪贴板注入串行化 | **废弃** -- RPA 改 API 调用 |
| ResourceAllocation 表 | 资源分配状态追踪 | **可复用**为容器分配记录 |

**兼容性说明**：Layer 1 与 Layer 2-4 完全解耦。先做 2-4 后补 1 无冲突。

---

## 3. 用户与身份模型设计

### 3.1 AstraUser 模型

```python
# src/models/astra_user.py

from sqlalchemy import Column, Integer, String, DateTime, JSON
from sqlalchemy.sql import func
from src.core.database import Base


class AstraUser(Base):
    """平台用户模型 -- 一等公民"""
    __tablename__ = 'astra_users'

    # ---- 身份标识 ----
    user_id = Column(String(64), primary_key=True)             # 飞书 open_id
    tenant_key = Column(String(64), nullable=True, index=True) # 飞书租户标识
    name = Column(String(128), nullable=True)
    avatar_url = Column(String(512), nullable=True)
    email = Column(String(256), nullable=True)

    # ---- 配额与分层 ----
    tier = Column(String(16), server_default='free', nullable=False)
    max_sessions = Column(Integer, server_default='10', nullable=False)
    max_storage_mb = Column(Integer, server_default='5120', nullable=False)  # 5GB

    # ---- 用户偏好 ----
    config = Column(JSON, server_default='{}')

    # ---- 组织架构预留 ----
    org_id = Column(String(64), nullable=True, index=True)
    department_id = Column(String(64), nullable=True)
    role = Column(String(32), nullable=True)

    # ---- 状态与审计 ----
    status = Column(String(16), server_default='active', nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    last_active_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
```

### 3.2 组织架构预留模型

> Phase 1 仅创建表结构，不实现业务逻辑。供未来权限管理框架使用。

```python
# src/models/organization.py

class Organization(Base):
    """组织模型（预留）"""
    __tablename__ = 'organizations'

    org_id = Column(String(64), primary_key=True)
    name = Column(String(256), nullable=False)
    tenant_key = Column(String(64), nullable=True, index=True)
    tier = Column(String(16), server_default='free')
    config = Column(JSON, server_default='{}')
    status = Column(String(16), server_default='active')
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class OrgMember(Base):
    """组织成员关系（预留）"""
    __tablename__ = 'org_members'

    id = Column(Integer, primary_key=True)
    org_id = Column(String(64), nullable=False, index=True)
    user_id = Column(String(64), nullable=False, index=True)
    role = Column(String(32), server_default='member')       # owner/admin/member
    permissions = Column(JSON, server_default='{}')
    status = Column(String(16), server_default='active')
    joined_at = Column(DateTime, server_default=func.now())
    # unique(org_id, user_id)
```

### 3.3 GatewaySession 扩展字段

在现有 `GatewaySession` 模型（`src/models/gateway_session.py`）基础上新增：

```python
# === Phase 1 新增字段 ===
user_id = Column(String(64), nullable=True, index=True)        # FK -> astra_users
user_name = Column(String(128), nullable=True)                  # 冗余存储减少 JOIN
project_name = Column(String(128), nullable=True)               # 语义化项目名
workspace_path = Column(String(512), nullable=True)             # 工作区绝对路径
outputs_path = Column(String(512), nullable=True)               # 产出物路径
workspace_status = Column(String(16), server_default='pending') # pending/active/archived
```

| 字段 | 说明 |
|------|------|
| `user_id` | 关联 AstraUser，nullable 兼容旧 Session |
| `user_name` | 冗余存储避免 JOIN，从 AstraUser 同步 |
| `project_name` | 可从消息首句自动生成 |
| `workspace_path` | 绝对路径，支持未来根目录迁移 |
| `outputs_path` | 产出物路径 |
| `workspace_status` | pending -> active -> archived 生命周期 |

### 3.4 Alembic 迁移计划

```python
# alembic/versions/xxx_add_isolation_fields.py

def upgrade():
    # 1. 新建 astra_users 表
    op.create_table('astra_users',
        sa.Column('user_id', sa.String(64), primary_key=True),
        sa.Column('tenant_key', sa.String(64), nullable=True),
        sa.Column('name', sa.String(128), nullable=True),
        sa.Column('avatar_url', sa.String(512), nullable=True),
        sa.Column('email', sa.String(256), nullable=True),
        sa.Column('tier', sa.String(16), server_default='free', nullable=False),
        sa.Column('max_sessions', sa.Integer, server_default='10', nullable=False),
        sa.Column('max_storage_mb', sa.Integer, server_default='5120', nullable=False),
        sa.Column('config', sa.JSON, server_default='{}'),
        sa.Column('org_id', sa.String(64), nullable=True),
        sa.Column('department_id', sa.String(64), nullable=True),
        sa.Column('role', sa.String(32), nullable=True),
        sa.Column('status', sa.String(16), server_default='active', nullable=False),
        sa.Column('created_at', sa.DateTime, server_default=sa.func.now()),
        sa.Column('last_active_at', sa.DateTime, server_default=sa.func.now()),
    )
    op.create_index('idx_user_tenant', 'astra_users', ['tenant_key'])
    op.create_index('idx_user_org', 'astra_users', ['org_id'])

    # 2. 新建组织架构预留表
    op.create_table('organizations',
        sa.Column('org_id', sa.String(64), primary_key=True),
        sa.Column('name', sa.String(256), nullable=False),
        sa.Column('tenant_key', sa.String(64), nullable=True),
        sa.Column('tier', sa.String(16), server_default='free'),
        sa.Column('config', sa.JSON, server_default='{}'),
        sa.Column('status', sa.String(16), server_default='active'),
        sa.Column('created_at', sa.DateTime, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime, server_default=sa.func.now()),
    )
    op.create_table('org_members',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('org_id', sa.String(64), nullable=False),
        sa.Column('user_id', sa.String(64), nullable=False),
        sa.Column('role', sa.String(32), server_default='member'),
        sa.Column('permissions', sa.JSON, server_default='{}'),
        sa.Column('status', sa.String(16), server_default='active'),
        sa.Column('joined_at', sa.DateTime, server_default=sa.func.now()),
    )
    op.create_unique_constraint('uq_org_member', 'org_members', ['org_id', 'user_id'])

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

### 3.5 UserService 接口

```python
# src/services/user_service.py

import logging
from typing import Optional
from sqlalchemy.orm import Session
from src.models.astra_user import AstraUser

logger = logging.getLogger(__name__)


class UserService:
    """用户管理服务"""

    def __init__(self, db: Session):
        self.db = db

    def get_or_create(self, user_id: str, name: str = None,
                      tenant_key: str = None) -> AstraUser:
        """获取或创建用户。飞书消息到达时自动调用。
        首次 -> 自动创建 AstraUser；已存在 -> 更新 last_active_at。"""
        user = self.db.query(AstraUser).filter(AstraUser.user_id == user_id).first()
        if user:
            from datetime import datetime
            user.last_active_at = datetime.utcnow()
            if name and not user.name:
                user.name = name
            self.db.flush()
            return user

        user = AstraUser(user_id=user_id, name=name, tenant_key=tenant_key)
        self.db.add(user)
        self.db.flush()
        logger.info(f"UserService: created user {user_id} name={name}")
        return user

    def get_user(self, user_id: str) -> Optional[AstraUser]:
        """获取用户信息"""
        return self.db.query(AstraUser).filter(AstraUser.user_id == user_id).first()

    def check_quota(self, user_id: str, resource: str) -> bool:
        """检查用户配额。resource: 'sessions' | 'storage'"""
        user = self.get_user(user_id)
        if not user:
            return False
        if resource == 'sessions':
            from src.models.gateway_session import GatewaySession
            active_count = (self.db.query(GatewaySession)
                .filter(GatewaySession.user_id == user_id,
                        GatewaySession.status == 'active')
                .count())
            return active_count < user.max_sessions
        return True

    def update_config(self, user_id: str, config: dict) -> None:
        """更新用户偏好配置"""
        user = self.get_user(user_id)
        if user:
            user.config = config
            self.db.flush()

    def list_users(self, tenant_key: str = None,
                   status: str = 'active') -> list[AstraUser]:
        """列出用户（支持按租户筛选）"""
        query = self.db.query(AstraUser).filter(AstraUser.status == status)
        if tenant_key:
            query = query.filter(AstraUser.tenant_key == tenant_key)
        return query.all()
```

### 3.6 user_id 获取链路

```text
飞书 WebSocket 消息到达
    |
    v
ws_message_handler.py 解析 event
    | event.sender.sender_id.open_id -> user_id
    | sender_name 从 event 或 ChatMember 获取
    |
    v
UserService.get_or_create(user_id, name, tenant_key)
    | 首次出现 -> 自动创建 AstraUser 记录
    | 已存在 -> 更新 last_active_at
    |
    v
SessionStore.create_or_update(bot_id, chat_id, user_id, ...)
    | GatewaySession.user_id = user_id
    |
    v
WorkspaceManager.create_workspace(user_id, session_id, ...)
    | 创建 data/workspaces/{user_id}/{session_id}/
    |
    v
用户级隔离生效
```

---

## 4. 目录与文件系统隔离

### 4.1 目录结构标准

```text
data/workspaces/
  +-- {user_id}/                           # Layer 4: 用户级隔离
  |   +-- gw_sess_{uuid_1}/                # Layer 3: 会话级隔离
  |   |   +-- .astra/                      # 系统元数据，严禁 Consumer 修改
  |   |   |   +-- session.json             # Session 元数据
  |   |   |   +-- secrets.enc.json         # 加密后的 API 凭证
  |   |   +-- attachments/                 # 用户上传附件
  |   |   +-- workspace/                   # [关键] Consumer 进程的绑定 cwd
  |   |   |   +-- CLAUDE.md                # 动态生成的系统级提示词
  |   |   |   +-- memory/
  |   |   |       +-- MEMORY.md            # Session 记忆文件
  |   |   +-- outputs/                     # 所有产出必须落在这里
  |   |       +-- docs/
  |   |       |   +-- reports/             # 分析报告
  |   |       |   +-- design/              # 设计文档
  |   |       +-- code/                    # 代码片段
  |   |       +-- assets/                  # 资源文件
  |   +-- gw_sess_{uuid_2}/               # 同一用户的另一个会话
  +-- {other_user_id}/                     # 另一个用户（完全隔离）
```

### 4.2 WorkspaceManager 服务

```python
# src/services/workspace_manager.py

import re
import json
import logging
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime

logger = logging.getLogger(__name__)

SESSION_ID_PATTERN = re.compile(r'^gw_sess_[0-9a-f]{32}$')
USER_ID_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')


@dataclass(frozen=True)
class WorkspaceInfo:
    workspace_path: str        # Claude cwd 路径
    outputs_path: str          # 产出物路径
    session_dir: str           # Session 根目录


class WorkspaceManager:
    """工作区管理器 -- 创建和管理用户/会话目录"""

    def __init__(self, root: Path, template_dir: Path):
        self._root = root               # data/workspaces/
        self._template_dir = template_dir # configs/workspace_templates/
        self._root.mkdir(parents=True, exist_ok=True)

    def create_workspace(
        self,
        user_id: str,
        session_id: str,
        project_name: str = None,
        consumer_adapter=None,
        guidance_kwargs: dict = None,
    ) -> WorkspaceInfo:
        """创建完整的用户级 + 会话级目录结构"""

        # 1. 格式验证
        if not USER_ID_PATTERN.match(user_id):
            raise ValueError(f"Invalid user_id format: {user_id}")
        if not SESSION_ID_PATTERN.match(session_id):
            raise ValueError(f"Invalid session_id format: {session_id}")

        # 2. Layer 4: 用户目录
        user_dir = self._root / user_id
        user_dir.mkdir(mode=0o700, exist_ok=True)

        # 3. Layer 3: 会话目录
        session_dir = user_dir / session_id
        session_dir.mkdir(mode=0o700, exist_ok=True)

        # 4. 创建标准子目录
        (session_dir / ".astra").mkdir(exist_ok=True)
        (session_dir / "outputs" / "docs" / "reports").mkdir(parents=True, exist_ok=True)
        (session_dir / "outputs" / "docs" / "design").mkdir(parents=True, exist_ok=True)
        (session_dir / "outputs" / "code").mkdir(parents=True, exist_ok=True)
        (session_dir / "outputs" / "assets").mkdir(parents=True, exist_ok=True)
        (session_dir / "attachments").mkdir(exist_ok=True)
        (session_dir / "workspace" / "memory").mkdir(parents=True, exist_ok=True)

        # 5. 写入元数据
        self._write_session_json(session_dir, session_id, user_id, project_name)
        self._write_secrets(session_dir)

        # 6. 通过 ConsumerAdapter 写入引导文件
        if consumer_adapter and guidance_kwargs:
            content = consumer_adapter.render_guidance(**guidance_kwargs)
            consumer_adapter.setup_workspace(session_dir, content)

        logger.info(f"WorkspaceManager: created workspace for user={user_id} session={session_id}")
        return WorkspaceInfo(
            workspace_path=str(session_dir / "workspace"),
            outputs_path=str(session_dir / "outputs"),
            session_dir=str(session_dir),
        )

    def refresh_workspace(self, session_dir: Path,
                          consumer_adapter=None, guidance_kwargs=None):
        """Session 恢复时刷新工作区（更新 CLAUDE.md、secrets）"""
        self._write_secrets(session_dir)
        if consumer_adapter and guidance_kwargs:
            content = consumer_adapter.render_guidance(**guidance_kwargs)
            consumer_adapter.setup_workspace(session_dir, content)

    def archive_workspace(self, session_dir: Path):
        """归档工作区至 workspaces_archived/"""
        archived_root = self._root.parent / "workspaces_archived"
        archived_root.mkdir(exist_ok=True)
        target = archived_root / session_dir.name
        session_dir.rename(target)
        logger.info(f"WorkspaceManager: archived {session_dir.name}")

    def validate_integrity(self, workspace: Path) -> bool:
        """验证无逃逸符号链接"""
        root = workspace.resolve()
        for item in workspace.rglob('*'):
            if item.is_symlink():
                target = item.resolve()
                try:
                    target.relative_to(root)
                except ValueError:
                    logger.warning(f"Symlink escape detected: {item} -> {target}")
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
        """写入加密的凭证文件（使用 src/core/crypto.py）"""
        import os
        from src.core.crypto import encrypt_value
        secrets = {
            "api_key": encrypt_value(os.environ.get("FEISHU_API_KEY", "")),
            "api_secret": encrypt_value(os.environ.get("FEISHU_API_SECRET", "")),
        }
        (session_dir / ".astra" / "secrets.enc.json").write_text(
            json.dumps(secrets, indent=2)
        )
```

### 4.3 locator.py 启动命令改造

当前 `src/processors/claude_code/locator.py` 中的 `build_new_session_command()` 和 `build_resume_command()` 需改造，绑定 cwd 到用户工作区：

```python
# src/processors/claude_code/locator.py -- 改造后

import shlex

def build_new_session_command(self, workspace_path: str = None) -> str:
    """构建新会话命令，绑定 cwd 到用户工作区"""
    if workspace_path:
        safe_path = shlex.quote(workspace_path)
        return f"cd {safe_path} && claude --dangerously-skip-permissions"
    return "claude --dangerously-skip-permissions"

def build_resume_command(self, session_id: str,
                         workspace_path: str = None) -> str:
    """构建恢复会话命令，绑定 cwd 到用户工作区"""
    if not session_id or len(session_id) < 8 or len(session_id) > 64:
        raise ValueError("Invalid session_id format")
    if not all(c.isalnum() or c in '-_' for c in session_id):
        raise ValueError("Invalid characters in session_id")
    safe_sid = shlex.quote(session_id)
    if workspace_path:
        safe_path = shlex.quote(workspace_path)
        return f"cd {safe_path} && claude --resume {safe_sid} --dangerously-skip-permissions"
    return f"claude --resume {safe_sid} --dangerously-skip-permissions"
```

---

## 5. Consumer 行为约束与 Hooks 安全屏障

### 5.1 ConsumerAdapter 接口

```python
# src/services/consumer_adapter.py

from abc import ABC, abstractmethod
from pathlib import Path


class ConsumerAdapter(ABC):
    """消费者适配器基类 -- 为不同 Consumer 提供差异化工作区配置"""

    @abstractmethod
    def render_guidance(self, session_id: str, user_id: str, user_name: str,
                        project_name: str, workspace_path: Path, outputs_path: Path,
                        bot_id: str, created_at: str, current_task: str = "") -> str:
        """渲染消费者专属引导内容"""

    @abstractmethod
    def setup_workspace(self, session_dir: Path, guidance_content: str) -> None:
        """将引导内容写入工作区"""

    @abstractmethod
    def get_guidance_filename(self) -> str:
        """返回引导文件名"""
```

### 5.2 ClaudeCodeAdapter 实现

```python
# src/services/adapters/claude_code_adapter.py

from pathlib import Path
from jinja2 import Environment, FileSystemLoader
from src.services.consumer_adapter import ConsumerAdapter


class ClaudeCodeAdapter(ConsumerAdapter):
    """Claude Code 适配器"""

    TEMPLATE_DIR = Path("configs/workspace_templates/claude_code")

    def render_guidance(self, **kwargs) -> str:
        env = Environment(
            loader=FileSystemLoader(str(self.TEMPLATE_DIR)),
            keep_trailing_newline=True,
        )
        return env.get_template("CLAUDE.md.j2").render(**kwargs)

    def setup_workspace(self, session_dir: Path, guidance_content: str) -> None:
        work_dir = session_dir / "workspace"
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "CLAUDE.md").write_text(guidance_content)
        memory_dir = work_dir / "memory"
        memory_dir.mkdir(exist_ok=True)
        if not (memory_dir / "MEMORY.md").exists():
            (memory_dir / "MEMORY.md").write_text("# Session Memory\n\n")

    def get_guidance_filename(self) -> str:
        return "CLAUDE.md"
```

**Consumer 差异化对照表**：

| Consumer | 配置文件 | Hooks 支持 | Resume | Phase 1 优先级 |
|----------|----------|------------|--------|---------------|
| **Claude Code** | `CLAUDE.md` | Pre/Post | 支持 | **P0（首先适配）** |
| Cursor | `.cursorrules` | 无 | 不支持 | P2 |
| Antigravity | 待调研 | 待调研 | 待调研 | P3 |

**模板文件管理**：

```text
configs/workspace_templates/
  claude_code/
    CLAUDE.md.j2           # Claude Code 引导模板
    MEMORY.md.j2           # 记忆文件模板
  cursor/
    .cursorrules.j2        # Cursor 规则模板（Phase 1 不实施）
```

### 5.3 CLAUDE.md 模板

```markdown
{# configs/workspace_templates/claude_code/CLAUDE.md.j2 #}

# Astra Session: {{ session_id }}

> Astra Gateway 为您创建的 Session 工作区。请严格遵守以下规则。

## Session 信息
- **Session ID**: `{{ session_id }}`
- **项目名称**: {{ project_name }}
- **用户**: {{ user_name }}（{{ user_id }}）
- **Bot**: {{ bot_id }}
- **创建时间**: {{ created_at }}

## 工作区路径
- **工作目录**: `{{ workspace_path }}`
- **产出物目录**: `{{ outputs_path }}`

## 核心规则（强制遵守）

### 产出物归档规则
1. **所有文档写入 `outputs/docs/` 目录**
   - 报告类: `outputs/docs/reports/{subject}_{YYYYMMDD}.md`
   - 设计类: `outputs/docs/design/{subject}_{YYYYMMDD}.md`
2. **所有代码片段写入 `outputs/code/` 目录**
3. **禁止在 workspace/ 根目录创建散落文件**

### 飞书通信规则（强制）
- **双通道同步**: 所有回复必须同时发送飞书卡片消息
- **禁止**: AskUserQuestion / ExitPlanMode 等终端交互控件

### 安全边界（强制）
- **禁止访问其他用户目录**: 不得读写当前 Session 之外的路径
- **禁止访问 .astra/ 目录**: 平台元数据，不得修改

### 用户确认规则
- 排查问题时不修改代码，先飞书发问题描述和方案
- 功能/服务要有验证结果确认

## 当前任务

{{ current_task }}
```

### 5.4 Hooks 多 Session 适配原则

Hooks 在 `~/.claude/settings.json` 全局配置，但脚本通过 Claude 进程的 `cwd` 动态推导 Session 上下文，**无需硬编码路径**：

```bash
# 所有 Hook 脚本的公共头部
WORKSPACE_DIR=$(pwd)                           # Claude cwd = workspace/
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"      # Session 根目录
USER_DIR="$(dirname "$SESSION_DIR")"           # 用户目录
WORKSPACES_ROOT="$(dirname "$USER_DIR")"       # workspaces 根
```

### 5.5 防线一：文件写入审计 (PreToolUse)

```bash
#!/bin/bash
# ~/.claude/hooks/validate_output_path.sh

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // empty')

if [[ "$TOOL_NAME" != "Write" && "$TOOL_NAME" != "Edit" && "$TOOL_NAME" != "MultiEdit" ]]; then
    echo '{}'; exit 0
fi

WORKSPACE_DIR=$(pwd)
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"

if [[ "$FILE_PATH" == *.md ]]; then
    BASENAME=$(basename "$FILE_PATH")
    # 白名单
    if [[ "$BASENAME" == "CLAUDE.md" || "$BASENAME" == "README.md" || "$BASENAME" == "MEMORY.md" ]]; then
        echo '{}'; exit 0
    fi
    # 绝对路径化
    [[ "$FILE_PATH" != /* ]] && FILE_PATH="$WORKSPACE_DIR/$FILE_PATH"
    FILE_PATH=$(realpath -m "$FILE_PATH" 2>/dev/null || echo "$FILE_PATH")
    # 允许目录
    if [[ "$FILE_PATH" == "$SESSION_DIR/outputs/"* || "$FILE_PATH" == "$WORKSPACE_DIR/memory/"* ]]; then
        echo '{}'; exit 0
    fi
    echo '{"decision":"block","reason":"[Hook] .md 文件必须写入 outputs/docs/ 目录。"}'
    exit 2
fi

echo '{}'; exit 0
```

### 5.6 防线二：Bash 命令审计 (PreToolUse)

```bash
#!/bin/bash
# ~/.claude/hooks/audit_bash_command.sh

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')
[[ "$TOOL_NAME" != "Bash" ]] && echo '{}' && exit 0

COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // empty')
WORKSPACE_DIR=$(pwd)
SESSION_DIR="$(dirname "$WORKSPACE_DIR")"
USER_DIR="$(dirname "$SESSION_DIR")"
WORKSPACES_ROOT="$(dirname "$USER_DIR")"

# 检测跨 Session 目录访问
if echo "$COMMAND" | grep -qE "(${WORKSPACES_ROOT}/[^/]+/[^/]+)" 2>/dev/null; then
    REFERENCED_PATH=$(echo "$COMMAND" | grep -oE "${WORKSPACES_ROOT}/[^/]+/[^/ ]+" | head -1)
    if [[ "$REFERENCED_PATH" != "$SESSION_DIR"* ]]; then
        echo '{"decision":"block","reason":"[Hook] 安全违规：禁止访问其他 Session 的工作区。"}'
        exit 2
    fi
fi

# 检测绝对路径逃逸
if echo "$COMMAND" | grep -qE "data/workspaces/" 2>/dev/null; then
    if ! echo "$COMMAND" | grep -q "$SESSION_DIR" 2>/dev/null; then
        echo '{"decision":"block","reason":"[Hook] 安全违规：禁止访问其他用户的工作区。"}'
        exit 2
    fi
fi

echo '{}'; exit 0
```

### 5.7 防线三：飞书自动同步 (PostToolUse)

```bash
#!/bin/bash
# ~/.claude/hooks/sync_to_feishu.sh

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // empty')
[[ "$TOOL_NAME" != "Write" ]] && exit 0

SESSION_DIR="$(dirname "$(pwd)")"

if [[ "$FILE_PATH" == *outputs/docs/*.md ]]; then
    python3 ~/.claude/scripts/publish_doc.py \
        "$FILE_PATH" "$SESSION_DIR/.astra/session.json"
fi
exit 0
```

### 5.8 Hooks 配置 (settings.json)

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [{"type": "command", "command": "~/.claude/hooks/validate_output_path.sh"}]
      },
      {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": "~/.claude/hooks/audit_bash_command.sh"}]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write",
        "hooks": [{"type": "command", "command": "~/.claude/hooks/sync_to_feishu.sh"}]
      }
    ]
  }
}
```

### 5.9 安全防线汇总

| 防线 | 机制 | 可防范 | 局限 |
|------|------|--------|------|
| Claude cwd | 进程工作目录限制 | 默认只看 workspace/ | 不阻止绝对路径 |
| CLAUDE.md | 声明式引导 | 主动遵守时有效 | 软约束 |
| Write/Edit Hook | PreToolUse 路径验证 | 违规写入被阻止 | 不覆盖 Bash 写入 |
| **Bash 审计 Hook** | PreToolUse 命令审计 | 跨目录访问被阻止 | 复杂混淆可能绕过 |
| secrets 加密 | Fernet 加密 (`src/core/crypto.py`) | 明文凭证不暴露 | 解密函数可被调用 |
| 符号链接检测 | `validate_integrity()` | 逃逸 symlink 被检测 | 运行时需定期检查 |

---

## 6. Session 生命周期

### 6.1 状态与工作区操作映射

```text
Session 状态               workspace_status    工作区操作
---------------------------------------------------------------------
消息到达                    pending           -> SessionStore.create_or_update()
                                               UserService.get_or_create(user_id)

工作区创建                  active            -> WorkspaceManager.create_workspace()
                                               |- 创建目录结构
                                               |- ConsumerAdapter.render_guidance()
                                               +- 写入 session.json + secrets.enc.json

Claude 运行中              active            -> Claude cwd = workspace/
                                               |- Hooks 实时验证
                                               +- PostToolUse 飞书同步

Session 恢复               active            -> WorkspaceManager.refresh_workspace()
                                               +- cd workspace/ && claude --resume

Session 关闭               archived          -> WorkspaceManager.archive_workspace()
                                               +- 移至 workspaces_archived/

过期清理（30天后）          deleted           -> 安全删除归档工作区
```

### 6.2 SessionOrchestrator 集成

```python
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
        bot_id=bot_id, chat_id=message.chat_id,
        user_id=user.user_id, user_name=user.name,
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
                "workspace_path": str(Path(info.workspace_path)),
                "outputs_path": str(Path(info.outputs_path)),
                "bot_id": bot_id,
                "created_at": session.created_at.isoformat(),
                "current_task": message.text,
            },
        )
        session.workspace_path = info.workspace_path
        session.outputs_path = info.outputs_path
        session.workspace_status = 'active'

    # 5. 启动 Claude Code
    start_cmd = locator.build_new_session_command(session.workspace_path)
    ...
```

---

## 7. 演进路线图 (Roadmap)

### Phase 1: 逻辑与 Hook 强管控隔离（当前重点，1-2 周）

**范围**：Layer 2 + 3 + 4 | **成本**：$15/月 | **适用**：<10 用户

```text
Phase 1 实施清单：
|- 人员管理
|   |- 创建 AstraUser 模型 + Alembic 迁移
|   |- 创建 Organization/OrgMember 预留表
|   |- 实现 UserService（get_or_create, check_quota）
|   +- WebSocket 消息处理集成 user_id 获取
|- Layer 4: 用户隔离
|   |- 实现 WorkspaceManager
|   |- 用户级目录 {user_id}/
|   +- 安全配置（shlex.quote, 符号链接检测）
|- Layer 3: 会话隔离
|   |- GatewaySession 新增字段 + Alembic 迁移
|   |- 修改 locator.py 使用 cd {workspace}
|   +- Session 恢复支持 workspace 刷新
|- Layer 2: 行为约束
|   |- 创建 CLAUDE.md.j2 模板
|   |- 实现 ConsumerAdapter + ClaudeCodeAdapter
|   |- 创建 PreToolUse Hook（路径验证）
|   |- 创建 PreToolUse Hook（Bash 审计）
|   +- 创建 PostToolUse Hook（飞书同步）
+- 集成测试
```

### Phase 2: Docker Compose 容器隔离（中期，用户 >10）

**成本**：$35/月/用户 | **适用**：10-100 用户

每个 Session 对应独立 Docker Compose Stack：

```yaml
# docker-compose.session.yml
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

Layer 1 的 BrowserPool/InjectionQueue 被容器天然替代。

### Phase 3: K8s 云原生架构（远期，用户 >100）

**成本**：$20/月/活跃用户 | **适用**：>100 用户

Namespace 级别硬隔离 + Pod 弹性调度 + NetworkPolicy 网络隔离。

### 定价分层建议

| 层级 | 月费 | 隔离级别 | 配额 | 目标用户 |
|------|------|----------|------|----------|
| Free | $0 | Phase 1 逻辑隔离 | 3 Session / 1GB | 试用 |
| Pro | $20 | Phase 2 容器隔离 | 10 Session / 5GB | 个人开发者 |
| Team | $99/人 | Phase 3 网络隔离 | 50 Session / 20GB | 小团队 |
| Enterprise | 定制 | 物理隔离 | 不限 | 企业 |

---

## 8. 验收标准

| # | 检查项 | 验收标准 | 验证方法 |
|---|--------|----------|----------|
| 1 | 用户自动创建 | 飞书消息到达时自动创建 AstraUser | 查数据库 `astra_users` |
| 2 | 用户配额 | 超过 max_sessions 时阻止新 Session | 模拟超额 |
| 3 | 工作区目录 | `data/workspaces/{user_id}/{session_id}/` 结构正确 | 检查文件系统 |
| 4 | CLAUDE.md 生成 | 包含 Session 信息和输出路径 | 检查文件内容 |
| 5 | Claude cwd | 进程工作目录为 workspace/ | `ps aux` 检查 |
| 6 | 路径验证 Hook | 违规 .md 路径被阻止 | 尝试创建违规文件 |
| 7 | Bash 审计 Hook | 跨 Session 目录访问被阻止 | 尝试 cat 其他用户目录 |
| 8 | 凭证安全 | secrets.enc.json 加密存储 | 检查文件非明文 |
| 9 | 产出物归档 | 文档在 outputs/docs/ | 检查文件位置 |
| 10 | Session 恢复 | CLAUDE.md 刷新，cwd 正确 | 恢复后验证 |

---

## 附录 A：被整合文档

| 文档 | 整合内容 | 状态 |
|------|----------|------|
| `multi_dimension_isolation_design_20260331.md` | 四层模型、数据模型、Hook 脚本、Session 生命周期 | archived |
| `session_workspace_revised_design_20260330.md` | Layer 2 行为约束（CLAUDE.md + Hooks） | archived |
| `deep_isolation_final_design_20260330.md` | Layer 1 资源调度 + Layer 3/4 目录隔离 | archived |
| `consumer_guidance_design_20260330.md` | ConsumerAdapter 接口、模板管理、Consumer 差异化 | superseded |

## 附录 B：相关分析文档

| 文档 | 类型 | 状态 |
|------|------|------|
| `container_isolation_analysis_20260330.md` | 技术分析（四种方案对比） | reference |
| `multi_tenant_isolation_security_assessment_20260330.md` | 安全风险评估 | active |
| `multi_tenant_isolation_analysis_20260330.md` | 成本与用户体验分析 | active |
| `hooks_enforcement_analysis_20260330.md` | Hooks 强制执行分析 | active |
| `isolation_design_review_20260331.md` | 综合评审报告 | active |

---

*本文档为 Astra Gateway 多租户隔离及安全的最终实施蓝图，整合了此前所有设计文档与评审成果。各模块的开发实施请遵守本文档定义的数据契约和接口规范。*
