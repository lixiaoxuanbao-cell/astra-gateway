---
title: Gateway Session 项目管理功能安全评估报告
source: docs/reports/session_workspace_security_assessment_20260330.md
type: report
status: active
version: "1.0"
created: 2026-03-30
updated: 2026-03-30
owner: astra
project: astra_gateway
---

# Gateway Session 项目管理功能安全评估报告

## 1. 评估背景

### 1.1 系统架构概述

Astra Gateway 是一个 AI 开发工具路由平台，核心架构：

```
输入渠道（飞书/钉钉/IM） → Astra Core 平台层 → 消费者（Claude Code/Antigravity/Cursor）
```

### 1.2 Session 项目管理需求

- 每个 Gateway Session 创建独立文件夹目录
- Claude AI 以该目录为工作路径启动
- 用户文档、资料存储在项目目录
- 消费者专属文档纳入记忆体系

### 1.3 当前实现状态

- `GatewaySession` 模型已存在，session_id 格式：`gw_sess_{uuid.hex}`
- `SessionStore` 服务管理会话生命周期
- 工作区目录设计：`data/workspaces/{session_id}/`
- 平台化适配器框架设计完成，但尚未实施

---

## 2. 安全风险评估

### 2.1 路径注入风险

**风险等级：低（LOW）**

#### 分析

| 项目 | 当前状态 | 评估 |
|------|----------|------|
| Session ID 格式 | `gw_sess_{uuid.uuid4().hex}` | 系统生成，非用户输入 |
| UUID 特性 | 32 字符十六进制字符串 | 无特殊字符，无路径遍历风险 |
| 目录结构 | `{WORKSPACE_ROOT}/{session_id}/` | session_id 直接作为目录名 |

#### 代码证据

```python
# src/services/session_store.py:77
session_id = f"gw_sess_{uuid.uuid4().hex}"
```

UUID4 生成的 32 字符十六进制字符串，字符集为 `[0-9a-f]`，不含 `.`、`/`、`..` 等路径遍历字符。

#### 结论

**当前实现安全**。Session ID 完全由系统控制，无用户输入参与。

#### 建议措施

虽然当前低风险，仍建议添加防御性验证：

```python
import re

SESSION_ID_PATTERN = re.compile(r'^gw_sess_[0-9a-f]{32}$')

def validate_session_id(session_id: str) -> bool:
    """验证 session_id 格式是否符合预期"""
    return bool(SESSION_ID_PATTERN.match(session_id))

def get_workspace_path(root: Path, session_id: str) -> Path:
    """安全地获取工作区路径"""
    if not validate_session_id(session_id):
        raise ValueError(f"Invalid session_id format: {session_id}")
    path = root / session_id
    # 防止路径逃逸：确认解析后的路径仍在 root 内
    path.resolve().relative_to(root.resolve())
    return path
```

---

### 2.2 权限隔离风险

**风险等级：高（HIGH）**

#### 分析

| 风险点 | 当前状态 | 影响 |
|--------|----------|------|
| 用户隔离 | 无实现 | 用户 A 可访问用户 B 的 Session 目录 |
| 进程权限 | Claude 进程以当前用户身份运行 | 无 OS 级权限隔离 |
| 文件权限 | 默认 umask | 所有目录/文件权限相同 |

#### 攻击场景

1. **跨用户数据访问**：用户 A 的 Claude 进程可读取用户 B 工作区中的敏感文档
2. **进程间干扰**：多个 Claude 进程共享同一用户权限，可互相修改工作区
3. **恶意注入**：攻击者通过飞书消息诱导 Claude 读取其他用户的记忆文件

#### 结论

**当前无隔离机制**。多用户环境下存在数据泄露风险。

#### 建议措施

**方案 A：用户级目录隔离（推荐）**

```
{WORKSPACE_ROOT}/
  └── {user_id}/                  # 用户级隔离目录
      └── {session_id}/
          ├── .astra/
          ├── workspace/
          └── ...
```

实现要点：
1. 飞书消息携带 `user_id`（open_id 或 user_id）
2. `GatewaySession` 新增 `user_id` 字段
3. `WorkspaceManager.create()` 创建用户级父目录

**方案 B：权限位隔离**

```python
import os

def create_session_directory(path: Path, user_id: str) -> None:
    """创建会话目录并设置权限"""
    path.mkdir(parents=True, exist_ok=True)
    # 仅允许 owner 访问
    os.chmod(path, 0o700)
```

局限性：同一 OS 用户下的进程仍可绕过。

**方案 C：容器化隔离（长期）**

使用 Docker/Podman 为每个 Session 启动独立容器，实现 OS 级隔离。

---

### 2.3 敏感数据泄露风险

**风险等级：中（MEDIUM）**

#### 分析

| 数据类型 | 存储位置 | 风险 |
|----------|----------|------|
| 用户上传文档 | `attachments/` | 本地明文存储，可被其他进程读取 |
| Claude 记忆文件 | `.consumer/memory/MEMORY.md` | 包含用户偏好、历史对话摘要 |
| 平台上下文 | `.astra/context.md` | 包含用户身份信息 |
| 会话元数据 | `.astra/session.json` | 包含 chat_id、bot_id 关联信息 |

#### 泄露途径

1. **本地文件系统访问**：其他进程/用户直接读取
2. **备份泄露**：工作区归档后未加密，备份介质泄露
3. **日志泄露**：错误日志可能包含文件路径或内容摘要
4. **调试输出**：开发模式下可能打印敏感内容

#### 结论

**本地存储无加密**。敏感文档以明文形式存储在磁盘。

#### 建议措施

1. **敏感文件加密**

```python
from cryptography.ferno import Fernet

class SecureStorage:
    def __init__(self, key: bytes):
        self._fernet = Fernet(key)

    def encrypt_file(self, src: Path, dst: Path) -> None:
        content = src.read_bytes()
        encrypted = self._fernet.encrypt(content)
        dst.write_bytes(encrypted)

    def decrypt_file(self, src: Path) -> bytes:
        encrypted = src.read_bytes()
        return self._fernet.decrypt(encrypted)
```

应用范围：`attachments/` 下的用户上传文件、`.consumer/memory/` 下的记忆文件。

2. **日志脱敏**

```python
SENSITIVE_PATHS = ['.consumer/memory/', '.astra/session.json', 'attachments/']

def sanitize_log_path(path: str) -> str:
    for sensitive in SENSITIVE_PATHS:
        if sensitive in path:
            return f"<sensitive:{path.split('/')[-1]}>"
    return path
```

3. **归档加密**

```python
def archive_workspace(workspace: Path, archive_root: Path, key: bytes) -> None:
    """安全归档工作区"""
    # 1. 打包
    tar_path = archive_root / f"{workspace.name}.tar.gz"
    subprocess.run(["tar", "-czf", str(tar_path), "-C", str(workspace.parent), workspace.name])

    # 2. 加密
    encrypted_path = archive_root / f"{workspace.name}.enc"
    encrypt_file(tar_path, encrypted_path, key)

    # 3. 安全删除源文件
    secure_delete(workspace)
    secure_delete(tar_path)
```

---

### 2.4 资源滥用风险

**风险等级：中（MEDIUM）**

#### 分析

| 攻击类型 | 场景 | 影响 |
|----------|------|------|
| 磁盘耗尽 | 恶意用户创建大量 Session | 占满磁盘，拒绝服务 |
| 大文件上传 | 用户上传超大附件 | 单个 Session 占用过大 |
| 无限目录创建 | 每次对话创建新 Session | 目录数量爆炸 |

#### 当前防护

| 防护措施 | 状态 | 效果 |
|----------|------|------|
| Session TTL | 60 分钟默认 | 过期后标记 expired，但不删除目录 |
| 清理策略 | `cleanup_expired()` | 仅更新状态，不删除文件 |
| 单例锁 | `fcntl.flock` | 防止 RPA 进程重复，但不防 Session 数量 |

#### 结论

**无资源限制机制**。恶意用户可无限制创建 Session 和上传文件。

#### 建议措施

1. **Session 数量限制**

```python
# GatewaySession 模型新增字段
max_sessions_per_user = Column(Integer, server_default='10')

# SessionStore 检查
def create_or_update(self, bot_id, chat_id, user_id, ...):
    count = self.db.query(GatewaySession).filter(
        GatewaySession.user_id == user_id,
        GatewaySession.status.in_(['active', 'idle'])
    ).count()

    if count >= MAX_SESSIONS_PER_USER:
        raise ResourceLimitError(f"Max sessions ({MAX_SESSIONS_PER_USER}) reached for user {user_id}")
```

2. **磁盘空间监控**

```python
import shutil

class WorkspaceQuota:
    def __init__(self, root: Path, max_gb: float = 10):
        self._root = root
        self._max_bytes = max_gb * 1024**3

    def check_available(self) -> bool:
        usage = shutil.disk_usage(self._root)
        return usage.free > self._max_bytes * 0.2  # 保留 20% 缓冲

    def get_user_usage(self, user_id: str) -> int:
        user_dir = self._root / user_id
        if not user_dir.exists():
            return 0
        return sum(f.stat().st_size for f in user_dir.rglob('*') if f.is_file())
```

3. **自动清理定时任务**

```python
def cleanup_archived_workspaces(max_age_days: int = 30) -> int:
    """删除超龄归档工作区"""
    archive_root = Path("data/workspaces_archived")
    cutoff = datetime.utcnow().timestamp() - max_age_days * 86400

    count = 0
    for entry in archive_root.iterdir():
        if entry.is_dir() and entry.stat().st_mtime < cutoff:
            shutil.rmtree(entry)
            count += 1
    return count
```

---

### 2.5 代码注入风险

**风险等级：高（HIGH）**

#### 分析

| 风险点 | 机制 | 潜在危害 |
|--------|------|----------|
| Claude 工作目录 | 用户文件可能被 Claude 执行 | Claude 可读写/执行任意文件 |
| 模板注入 | CLAUDE.md 模板变量 | 模板渲染可能注入恶意内容 |
| 符号链接 | `.consumer/` 符号链接 | 可链接到系统敏感目录 |
| 附件执行 | 上传的可执行文件 | Claude 可能误执行恶意脚本 |

#### 攻击场景

1. **符号链接逃逸**

```python
# 恶意用户上传包含符号链接的压缩包
workspace/
  └── malicious_link -> /etc/passwd
```

Claude 读取该链接时，实际读取系统敏感文件。

2. **模板变量注入**

```markdown
# 如果用户名包含恶意模板语法
User: {{ malicious_template_code }}
```

Jinja2 模板渲染时可能执行恶意代码。

3. **命令注入**

```bash
# build_start_command 当前实现
return f"cd {work_dir} && claude --dangerously-skip-permissions"
```

如果 `work_dir` 包含特殊字符，可能注入 shell 命令。

#### 结论

**工作区文件可被 Claude 访问/执行**。需要严格控制工作区内容。

#### 建议措施

1. **符号链接检测**

```python
def validate_workspace_integrity(workspace: Path) -> bool:
    """检查工作区无逃逸符号链接"""
    for item in workspace.rglob('*'):
        if item.is_symlink():
            target = item.resolve()
            # 确保符号链接目标仍在工作区内
            try:
                target.relative_to(workspace.resolve())
            except ValueError:
                logger.warning(f"Symlink escape detected: {item} -> {target}")
                return False
    return True
```

2. **路径安全构建命令**

```python
import shlex

def build_start_command(work_dir: Path) -> str:
    """安全构建启动命令"""
    # 使用 shlex.quote 防止命令注入
    safe_path = shlex.quote(str(work_dir.resolve()))
    return f"cd {safe_path} && claude --dangerously-skip-permissions"
```

3. **模板沙箱**

```python
from jinja2 import Environment, SandboxedEnvironment

def render_claude_md(template_path: Path, context: dict) -> str:
    """安全渲染模板"""
    env = SandboxedEnvironment(
        loader=FileSystemLoader(str(template_path.parent)),
        autoescape=True,  # 自动转义 HTML
    )
    template = env.get_template(template_path.name)

    # 过滤危险变量
    safe_context = {
        k: str(v).replace('{', '').replace('}', '')  # 移除模板语法
        for k, v in context.items()
    }
    return template.render(**safe_context)
```

4. **附件类型白名单**

```python
ALLOWED_EXTENSIONS = {'.txt', '.md', '.pdf', '.json', '.yaml', '.csv', '.png', '.jpg'}

def validate_attachment(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise SecurityError(f"Attachment type not allowed: {ext}")
    return True
```

---

### 2.6 清理策略安全风险

**风险等级：中（MEDIUM）**

#### 分析

| 清理动作 | 当前实现 | 风险 |
|----------|----------|------|
| Session 过期 | 仅更新状态为 expired | 目录保留，数据可恢复 |
| 目录删除 | `shutil.rmtree()` | 无安全删除，数据可被取证恢复 |
| 归档移动 | `shutil.move()` 到 archived 目录 | 未加密，备份泄露风险 |

#### 数据恢复风险

使用 `shutil.rmtree()` 删除文件后，文件内容仍存在于磁盘扇区，可通过取证工具恢复。

#### 结论

**删除不彻底**。敏感数据可能被恢复。

#### 建议措施

1. **安全删除实现**

```python
import os
import random

def secure_delete_file(path: Path, passes: int = 3) -> None:
    """安全删除文件（多轮覆写后删除）"""
    if not path.is_file():
        return

    size = path.stat().st_size
    for _ in range(passes):
        # 覆写随机数据
        with open(path, 'wb') as f:
            f.write(os.urandom(size))
            f.flush()
            os.fsync(f.fileno())

    path.unlink()

def secure_delete_directory(path: Path) -> None:
    """安全删除目录"""
    for file in path.rglob('*'):
        if file.is_file():
            secure_delete_file(file)
    shutil.rmtree(path)
```

2. **敏感数据保留策略**

```python
SENSITIVE_SUBDIRS = ['.consumer/memory/', 'attachments/']

def archive_workspace_secure(workspace: Path) -> None:
    """安全归档：敏感子目录加密，非敏感直接删除"""
    for subdir in SENSITIVE_SUBDIRS:
        sensitive_path = workspace / subdir
        if sensitive_path.exists():
            encrypt_directory(sensitive_path)

    # 非敏感内容直接删除
    for item in workspace.iterdir():
        if item.name not in ['.consumer', 'attachments']:
            shutil.rmtree(item)
```

---

## 3. 风险汇总矩阵

| 风险项 | 等级 | 当前状态 | 建议优先级 |
|--------|------|----------|------------|
| 路径注入 | LOW | 安全（UUID 控制） | P3 - 防御性验证 |
| 权限隔离 | HIGH | 无隔离机制 | P1 - 用户级目录隔离 |
| 敏感数据泄露 | MEDIUM | 明文存储 | P2 - 关键文件加密 |
| 资源滥用 | MEDIUM | 无限制 | P2 - 配额+监控 |
| 代码注入 | HIGH | 无防护 | P1 - 符号链接检测+命令安全 |
| 清理安全 | MEDIUM | 普通删除 | P2 - 安全删除机制 |

---

## 4. 安全改进路线图

### Phase 1：必须立即实施（P1）

| 任务 | 工作量 | 实施位置 |
|------|--------|----------|
| 用户级目录隔离 | 2 天 | WorkspaceManager, GatewaySession 模型 |
| 符号链接检测 | 1 天 | WorkspaceManager.create() |
| 命令安全构建 | 0.5 天 | ConsumerAdapter.build_start_command() |

### Phase 2：短期改进（P2）

| 任务 | 工作量 | 实施位置 |
|------|--------|----------|
| 关键文件加密 | 2 天 | SecureStorage 类 |
| 磁盘配额监控 | 1 天 | WorkspaceQuota 类 |
| Session 数量限制 | 1 天 | SessionStore.create_or_update() |
| 安全删除机制 | 1 天 | WorkspaceManager.archive() |

### Phase 3：长期加固（P3）

| 任务 | 工作量 | 实施位置 |
|------|--------|----------|
| 防御性 session_id 验证 | 0.5 天 | get_workspace_path() |
| 附件类型白名单 | 1 天 | 附件上传处理逻辑 |
| 模板沙箱 | 1 天 | CLAUDE.md 渲染逻辑 |
| 容器化隔离 | 长期 | 架构演进 |

---

## 5. 代码修改建议

### 5.1 GatewaySession 模型扩展

```python
# src/models/gateway_session.py 新增字段

class GatewaySession(Base):
    ...
    # 用户隔离
    user_id = Column(String(64), nullable=True, index=True)

    # 资源限制
    workspace_size_bytes = Column(Integer, nullable=True)

    # 安全审计
    last_security_check = Column(DateTime, nullable=True)
    integrity_verified = Column(Boolean, server_default='false')
```

### 5.2 WorkspaceManager 安全改造

```python
# src/services/workspace_manager.py 安全增强

class WorkspaceManager:

    def create(self, session: GatewaySession, ...) -> Path:
        # 1. 用户级目录
        user_root = self._root / (session.user_id or "default")
        workspace = user_root / session.session_id

        # 2. 创建目录（权限 700）
        workspace.mkdir(parents=True, mode=0o700, exist_ok=True)

        # 3. 验证 session_id 格式
        if not self._validate_session_id(session.session_id):
            raise SecurityError(f"Invalid session_id: {session.session_id}")

        # 4. 记录审计
        self._log_creation(workspace, session)

        return workspace

    def _validate_session_id(self, session_id: str) -> bool:
        """验证 session_id 格式"""
        return bool(re.match(r'^gw_sess_[0-9a-f]{32}$', session_id))

    def archive(self, session_id: str, ...) -> None:
        # 1. 符号链接检测
        if not self._validate_integrity(workspace):
            self._log_security_event("symlink_escape", session_id)

        # 2. 安全删除
        self._secure_delete(workspace)

    def _validate_integrity(self, workspace: Path) -> bool:
        """检查无逃逸符号链接"""
        for item in workspace.rglob('*'):
            if item.is_symlink():
                target = item.resolve()
                try:
                    target.relative_to(workspace.resolve())
                except ValueError:
                    return False
        return True
```

### 5.3 ClaudeCodeAdapter 安全改造

```python
# src/services/consumers/claude_code_adapter.py

import shlex

class ClaudeCodeAdapter(ConsumerAdapter):

    def build_start_command(self, workspace_root: Path, session: GatewaySession) -> str:
        work_dir = workspace_root / "workspace"

        # 安全路径构建（防止命令注入）
        safe_path = shlex.quote(str(work_dir.resolve()))

        return f"cd {safe_path} && claude --dangerously-skip-permissions"

    def setup_workspace(self, workspace_root: Path, ...) -> None:
        # 创建文件时检查符号链接目标
        if claude_md_path.exists() and claude_md_path.is_symlink():
            target = claude_md_path.resolve()
            if not self._is_safe_link_target(target, workspace_root):
                raise SecurityError(f"Unsafe symlink target: {target}")
```

---

## 6. 审计建议

### 6.1 安全审计日志

```python
# 在以下事件记录审计日志
AUDIT_EVENTS = [
    "workspace_created",        # 工作区创建
    "workspace_accessed",       # 工作区访问（通过 Claude）
    "workspace_archived",       # 工作区归档
    "symlink_detected",         # 符号链接逃逸检测
    "quota_exceeded",           # 配额超限
    "session_limit_reached",    # Session 数量超限
    "secure_delete_completed",  # 安全删除完成
]
```

### 6.2 定期安全检查

```python
def run_security_audit() -> dict:
    """定期安全审计任务"""
    results = {
        "total_sessions": 0,
        "symlink_escapes": 0,
        "quota_violations": 0,
        "unencrypted_sensitive": 0,
    }

    workspace_root = Path("data/workspaces")
    for user_dir in workspace_root.iterdir():
        for session_dir in user_dir.iterdir():
            results["total_sessions"] += 1

            # 检查符号链接
            if not validate_integrity(session_dir):
                results["symlink_escapes"] += 1

            # 检查敏感文件加密状态
            for sensitive in SENSITIVE_SUBDIRS:
                if (session_dir / sensitive).exists():
                    if not is_encrypted(session_dir / sensitive):
                        results["unencrypted_sensitive"] += 1

    return results
```

---

## 7. 结论

Gateway Session 项目管理功能的安全风险主要集中在：

1. **权限隔离（HIGH）**：当前无用户隔离机制，需立即实施用户级目录隔离
2. **代码注入（HIGH）**：工作区文件可被 Claude 执行，需严格控制符号链接和命令构建
3. **敏感数据泄露（MEDIUM）**：用户文档明文存储，建议加密关键文件
4. **资源滥用（MEDIUM）**：无 Session 数量和磁盘配额限制
5. **清理安全（MEDIUM）**：删除不彻底，敏感数据可能被恢复

**总体评估**：在实施 P1/P2 级安全改进后，风险等级可降至可接受范围。

---

## 8. 附录

### A. 安全检查清单

```markdown
## Session Workspace 安全检查清单

### 创建阶段
- [ ] Session ID 格式验证（UUID4 格式）
- [ ] 用户级目录隔离
- [ ] 目录权限设置（700）
- [ ] 符号链接检测（无逃逸）

### 运行阶段
- [ ] Claude 命令安全构建（shlex.quote）
- [ ] 附件类型白名单检查
- [ ] 磁盘配额监控
- [ ] Session 数量限制

### 清理阶段
- [ ] 敏感文件加密归档
- [ ] 安全删除（多轮覆写）
- [ ] 审计日志记录
```

### B. 参考标准

- OWASP Top 10 2021
- NIST SP 800-53 Rev.5 (AC-3 Access Control)
- CIS Benchmark for macOS/Linux File Permissions