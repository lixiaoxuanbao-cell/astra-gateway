---
title: PID会话绑定与窗口定位统一流程设计方案
source: docs/design/unified_pid_window_design_20260326.md
type: design
status: active
version: "3.1"
created: 2026-03-26
updated: 2026-03-26
owner: astra
---

# PID会话绑定与窗口定位统一流程设计方案

## 1. 设计概述

简化流程，**废弃标题定位**，采用更可靠的新开终端 + PID优先的策略：
- 优先使用已绑定的 PID
- PID 失效时使用 `claude --resume` 恢复（有 SessionID）
- 无 PID 或无 SessionID 时使用 `claude --dangerously-skip-permissions` 开启新会话
- 增量绑定更新
- 状态一致性保证

---

## 2. 核心流程设计

### 2.1 统一流程总图（v3.0 简化版）

```
┌─────────────────────────────────────────────────────────────────────┐
│                      消息处理入口（process_message）                  │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Step 1: 查询 GatewaySession (bot_id + chat_id)                    │
│  ├─ 查询条件: bot_id, chat_id, consumer_id, status='active'        │
│  └─ 返回: session 或 None                                            │
└─────────────────────────────────────────────────────────────────────┘
                                    │
        ┌───────────────────────────┴───────────────────────────┐
        │                           │                               │
        ▼                           ▼                               ▼
┌───────────────┐         ┌──────────────────┐          ┌───────────────┐
│  session 存在 │         │ session.pid 有效 │          │  新开终端       │
│  且有 pid     │──Yes───▶│  且进程存在       │──No───▶│  （见下方分支）   │
└───────────────┘         └──────────────────┘          └───────────────┘
        │                           │                               │
        ▼                           ▼                               ▼
┌──────────────────┐      ┌──────────────────┐          ┌──────────────────────────┐
│ Step 2: 通过 PID  │      │ Step 2: 通过 PID  │          │  Step 2: 新开终端分支    │
│ 查找窗口          │      │ 查找窗口 (成功)   │          │  (有 SessionID?）        │
└──────────────────┘      └──────────────────┘          └──────────────────────────┘
        │                           │                           │               │
        ▼                           ▼                           ▼               ▼
┌──────────────────┐      ┌──────────────────┐      ┌──────────────┐  ┌──────────────┐
│ 找到窗口?         │      │ Step 3: 获取 PID  │      │ Step 2A: 使用 │  │ Step 2B: 使用 │
└──────────────────┘      │ 和 Session ID     │      │ claude --resume│  │ claude 新会话   │
        │                   └──────────────────┘      │  恢复会话      │  │  --dangerously… │
        │ No                        │                   └──────────────┘  └──────────────┘
        ▼                           ▼                           │               │
┌──────────────────────────┐┌──────────────────┐                ▼               ▼
│  Step 2: 新开终端分支    ││ Step 4: 更新      │      ┌─────────────────────────────────────┐
│  (有 SessionID?）        ││ GatewaySession    │      │  Step 3: 获取 PID 和 Session ID     │
└──────────────────────────┘│ (增量更新)        │      └─────────────────────────────────────┘
        │                   └──────────────────┘                    │               │
        ▼                   │                                       ▼               ▼
┌──────────────┐  ┌──────────────┐          ┌─────────────────────────────────────┐
│ Step 2A: 使用 │  │ Step 2B: 使用 │          │  Step 4: 注入文本到窗口            │
│ claude --resume│  │ claude 新会话   │          │  (统一注入逻辑)                     │
│  恢复会话      │  │  --dangerously… │          └─────────────────────────────────────┘
└──────────────┘  └──────────────┘
        │                   │
        ▼                   ▼
```

---

## 3. 完整流程步骤（v3.0）

### Step 1: 查询 GatewaySession

**前置条件**：收到消息，已有 `bot_id` 和 `chat_id`

**操作**：
```python
# 查询当前活跃的 GatewaySession
session = db.query(GatewaySession)
    .filter(
        GatewaySession.bot_id == bot_id,
        GatewaySession.chat_id == chat_id,
        GatewaySession.consumer_id == consumer_id,
        GatewaySession.status == "active"
    )
    .first()
```

**结果分支**：
- **分支 A**: `session` 存在且 `session.pid` 不为空 → 进入 Step 2（尝试 PID 定位）
- **分支 B**: `session` 不存在，或 `session.pid` 为空 → 进入 Step 2（新开终端）

---

### Step 2: 尝试通过 PID 查找窗口（优先）

**输入**：`session.pid`、`session.consumer_session_id`

**子步骤**：

#### 2.1 PID 有效性检查

```python
def is_pid_valid(pid: int) -> bool:
    """检查 PID 是否仍然有效（进程存在）"""
    try:
        # 使用 kill -0 检查进程是否存在（不发送信号）
        os.kill(pid, 0)
        return True
    except OSError:
        return False
```

**结果分支**：
- PID 有效 → 继续 2.2
- PID 无效 → 进入 Step 2.5（新开终端分支选择）

#### 2.2 通过 PID 查找 TTY

```python
def get_tty_by_pid(pid: int) -> Optional[str]:
    """通过 PID 获取对应的 TTY 设备"""
    try:
        result = subprocess.run(
            ['ps', '-p', str(pid), '-o', 'tty='],
            capture_output=True,
            text=True,
            timeout=5
        )
        tty = result.stdout.strip()
        if tty and tty != '?':
            return f"/dev/{tty}" if not tty.startswith('/dev/') else tty
        return None
    except Exception:
        return None
```

**结果分支**：
- 找到 TTY → 继续 2.3
- 未找到 TTY → 进入 Step 2.5（新开终端分支选择）

#### 2.3 通过 TTY 查找窗口

```python
def find_window_by_tty(tty: str, pid: Optional[int] = None) -> dict:
    """通过 TTY 查找对应的终端窗口"""
    # 使用 AppleScript 遍历所有终端窗口的 TTY
    # 返回窗口信息
    pass
```

**结果分支**：
- 找到窗口 → 进入 Step 3（获取 PID 和 Session ID）
- 未找到窗口 → 进入 Step 2.5（新开终端分支选择）

#### 2.5 新开终端分支选择

```python
def select_new_session_strategy(session: Optional[GatewaySession]) -> str:
    """
    选择新开终端策略

    Returns:
        'resume': 使用 claude --resume 恢复
        'new': 使用 claude 开启新会话
    """
    if session and session.consumer_session_id:
        return 'resume'
    return 'new'
```

**结果分支**：
- `resume` → 进入 Step 2A（使用 `claude --resume` 恢复）
- `new` → 进入 Step 2B（使用 `claude` 开启新会话）

---

### Step 2A: 使用 `claude --resume` 恢复会话（有 SessionID）

**输入**：`session.consumer_session_id`

**子步骤**：

##### 2A.1 打开新终端窗口

```python
def open_new_terminal(app: str = "Terminal") -> dict:
    """
    打开新的终端窗口

    Args:
        app: "Terminal" 或 "iTerm2"

    Returns:
        {'app': app, 'window': window_name, 'tty': tty_path}
    """
    if app == "Terminal":
        script = '''
        tell application "Terminal"
            do script ""
            activate
            delay 0.5
            set newTab to selected tab of window 1
            set winName to name of window 1
            set ttyName to tty of newTab
            return {winName, ttyName}
        end tell
        '''
    else:  # iTerm2
        script = '''
        tell application "iTerm2"
            create window with default profile
            activate
            delay 0.5
            tell current session of current window
                set ttyName to tty
            end tell
            set winName to name of current window
            return {winName, ttyName}
        end tell
        '''

    try:
        result = subprocess.run(
            ['osascript', '-e', script],
            capture_output=True,
            text=True,
            timeout=10
        )

        if result.returncode == 0:
            lines = result.stdout.strip().split(', ')
            if len(lines) >= 2:
                win_name, tty_name = lines[0], lines[1]
                tty = f"/dev/{tty_name}" if not tty_name.startswith('/dev/') else tty_name
                return {
                    'success': True,
                    'app': app,
                    'window': win_name,
                    'tty': tty
                }
        return {'success': False, 'reason': 'terminal_open_failed'}

    except Exception as e:
        return {'success': False, 'reason': str(e)}
```

##### 2A.2 构建并注入 `claude --resume` 命令

```python
def build_resume_command(session_id: str) -> str:
    """
    构建 claude --resume 命令

    Args:
        session_id: Claude Session ID

    Returns:
        完整的命令字符串
    """
    return f"claude --resume {session_id} --dangerously-skip-permissions"
```

##### 2A.3 等待 Claude 启动并获取新 PID

```python
def wait_for_claude_start(tty: str, timeout_seconds: int = 30) -> Optional[Tuple[int, str]]:
    """
    等待 Claude Code 在指定 TTY 上启动

    Args:
        tty: TTY 设备路径
        timeout_seconds: 超时时间（秒）

    Returns:
        (pid, session_id) 元组，或 None
    """
    start_time = time.time()
    capture = ClaudeSessionCapture()

    while time.time() - start_time < timeout_seconds:
        pid = capture._get_claude_pid_by_tty(tty)
        if pid:
            session_id = capture._read_session_id(pid)
            if session_id:
                return (pid, session_id)
        time.sleep(0.5)

    return None
```

##### 2A.4 Step 2A 完整流程

```python
def resume_claude_session(self, session: GatewaySession) -> dict:
    """
    使用 claude --resume 恢复会话

    Args:
        session: GatewaySession 对象（必须有 consumer_session_id）

    Returns:
        {
            'success': bool,
            'app': str,
            'window': str,
            'tty': str,
            'pid': int,
            'session_id': str,
            'method': 'resume',
            'reason': str（失败时）
        }
    """
    # 1. 打开新终端
    term_result = self.open_new_terminal(app="Terminal")  # 优先使用 Terminal
    if not term_result['success']:
        # 尝试 iTerm2
        term_result = self.open_new_terminal(app="iTerm2")
        if not term_result['success']:
            return {'success': False, 'reason': 'cannot_open_terminal'}

    app = term_result['app']
    tty = term_result['tty']

    # 2. 构建并注入 resume 命令
    resume_cmd = self.build_resume_command(session.consumer_session_id)
    success, msg = activate_and_paste(resume_cmd, target_app=app)
    if not success:
        return {'success': False, 'reason': f'inject_failed: {msg}'}

    # 3. 等待 Claude 启动并获取新 PID
    logger.info(f"Waiting for Claude to start on TTY {tty}...")
    startup_result = self.wait_for_claude_start(tty)
    if not startup_result:
        return {'success': False, 'reason': 'claude_start_timeout'}

    new_pid, new_session_id = startup_result

    # 4. 返回成功结果
    return {
        'success': True,
        'app': app,
        'window': term_result['window'],
        'tty': tty,
        'pid': new_pid,
        'session_id': new_session_id,
        'method': 'resume'
    }
```

---

### Step 2B: 使用 `claude` 开启新会话（无 SessionID）

**输入**：无

**子步骤**：

##### 2B.1 打开新终端窗口（同 2A.1）

复用 `open_new_terminal()` 函数。

##### 2B.2 构建并注入新会话命令

```python
def build_new_session_command() -> str:
    """
    构建开启新 Claude 会话的命令

    Returns:
        完整的命令字符串
    """
    return "claude --dangerously-skip-permissions"
```

##### 2B.3 等待 Claude 启动并获取 PID（同 2A.3）

复用 `wait_for_claude_start()` 函数。

##### 2B.4 Step 2B 完整流程

```python
def start_new_claude_session(self) -> dict:
    """
    开启新的 Claude Code 会话

    Returns:
        {
            'success': bool,
            'app': str,
            'window': str,
            'tty': str,
            'pid': int,
            'session_id': str,
            'method': 'new',
            'reason': str（失败时）
        }
    """
    # 1. 打开新终端
    term_result = self.open_new_terminal(app="Terminal")
    if not term_result['success']:
        term_result = self.open_new_terminal(app="iTerm2")
        if not term_result['success']:
            return {'success': False, 'reason': 'cannot_open_terminal'}

    app = term_result['app']
    tty = term_result['tty']

    # 2. 构建并注入新会话命令
    new_cmd = self.build_new_session_command()
    success, msg = activate_and_paste(new_cmd, target_app=app)
    if not success:
        return {'success': False, 'reason': f'inject_failed: {msg}'}

    # 3. 等待 Claude 启动并获取 PID
    logger.info(f"Waiting for Claude to start on TTY {tty}...")
    startup_result = self.wait_for_claude_start(tty)
    if not startup_result:
        return {'success': False, 'reason': 'claude_start_timeout'}

    new_pid, new_session_id = startup_result

    # 4. 返回成功结果
    return {
        'success': True,
        'app': app,
        'window': term_result['window'],
        'tty': tty,
        'pid': new_pid,
        'session_id': new_session_id,
        'method': 'new'
    }
```

---

### Step 3: 获取 PID 和 Session ID

**输入**：窗口信息（含 TTY）

**子步骤**：

##### 3.1 TTY → PID

```python
# 使用已有的 _get_claude_pid_by_tty(tty)
pid = capture._get_claude_pid_by_tty(tty)
```

##### 3.2 PID → Session ID

```python
# 使用已有的 _read_session_id(pid)
session_id = capture._read_session_id(pid)
```

**输出**：`(pid, session_id)`

---

### Step 4: 绑定/更新 GatewaySession

**输入**：`session`（可能为 None）、`pid`、`session_id`

**子步骤**：

##### 4.1 创建或获取 GatewaySession

```python
if session is None:
    # 创建新会话
    session = session_store.create_or_update(...)
```

##### 4.2 更新会话信息（增量更新）

```python
# 只更新有变化的字段，避免覆盖已有信息
if session.pid != pid:
    session.pid = pid
    session.process_name = "claude_code"

if session.consumer_session_id != session_id:
    session.consumer_session_id = session_id

# 更新心跳时间
session.last_heartbeat = datetime.utcnow()
session.last_active_at = datetime.utcnow()

db.commit()
```

---

### Step 5: 统一注入文本

**输入**：窗口信息、待注入文本

**操作**：使用已有的 `activate_and_paste()` 逻辑

---

## 4. 接口设计（v3.0）

### 4.1 `ClaudeWindowLocator` 类

```python
class ClaudeWindowLocator:
    """Claude Code 窗口定位器（统一入口）"""

    def __init__(self):
        self.capture = ClaudeSessionCapture()

    def find_window(self, session: Optional[GatewaySession] = None) -> dict:
        """
        统一窗口查找入口（v3.0 简化版）

        Args:
            session: 当前 GatewaySession（可选，有则优先使用 PID）

        Returns:
            {
                'found': bool,
                'app': str,  # 'Terminal' 或 'iTerm2'
                'window': str,  # 窗口名称
                'tty': Optional[str],  # TTY 设备路径
                'pid': Optional[int],  # 进程 ID（如果已获取）
                'session_id': Optional[str],  # Claude Session ID
                'method': str,  # 'pid' | 'resume' | 'new'（定位方法）
                'reason': str,  # 失败原因（失败时）
            }
        """
        # 优先尝试 PID 定位
        if session and session.pid:
            result = self._find_by_pid(session.pid)
            if result['found']:
                return result

            # PID 定位失败，选择新开终端策略
            strategy = self.select_new_session_strategy(session)
            if strategy == 'resume':
                logger.info(f"PID {session.pid} not found, trying to resume session {session.consumer_session_id}")
                result = self._resume_session(session)
                if result['success']:
                    return result
                logger.warning(f"Resume failed, falling back to new session")

        # 开启新会话
        logger.info("Starting new Claude session")
        return self._start_new_session()

    def _find_by_pid(self, pid: int) -> dict:
        """通过 PID 查找窗口"""
        # 1. 检查 PID 有效性
        if not self._is_pid_valid(pid):
            return {'found': False, 'reason': 'pid_invalid'}

        # 2. 获取 TTY
        tty = self._get_tty_by_pid(pid)
        if not tty:
            return {'found': False, 'reason': 'tty_not_found'}

        # 3. 通过 TTY 查找窗口
        return self._find_window_by_tty(tty, pid)

    def _resume_session(self, session: GatewaySession) -> dict:
        """使用 claude --resume 恢复会话"""
        pass

    def _start_new_session(self) -> dict:
        """开启新的 Claude 会话"""
        pass

    def select_new_session_strategy(self, session: Optional[GatewaySession]) -> str:
        """选择新开终端策略"""
        if session and session.consumer_session_id:
            return 'resume'
        return 'new'

    def _is_pid_valid(self, pid: int) -> bool:
        """检查 PID 是否有效"""
        pass

    def _get_tty_by_pid(self, pid: int) -> Optional[str]:
        """通过 PID 获取 TTY"""
        pass

    def _find_window_by_tty(self, tty: str, pid: Optional[int] = None) -> dict:
        """通过 TTY 查找窗口"""
        pass
```

---

## 5. 实现阶段划分（v3.0）

### 阶段 1：基础绑定完善（P0）

**目标**：完善数据库绑定，同时写入 PID

**文件修改**：
1. `src/processors/claude_code/__main__.py`
   - 修改 `_capture_and_bind_consumer_session()`，添加 `pid`、`process_name`、`last_heartbeat` 绑定

**验证**：
- 发送测试消息
- 验证数据库中 `pid`、`consumer_session_id` 都已写入

---

### 阶段 2：PID 定位核心与统一入口（P0）

**目标**：实现通过 PID 查找窗口的核心逻辑，创建统一的窗口定位入口 `ClaudeWindowLocator`

**文件修改**：
1. `src/processors/claude_code/locator.py`
   - 新增 `ClaudeWindowLocator` 类（统一入口）
   - 新增 `_is_pid_valid()` 方法（PID有效性检查）
   - 新增 `_get_tty_by_pid()` 方法（通过PID查找TTY）
   - 新增 `_find_by_pid()` 方法（PID定位窗口）
   - 新增 `_find_by_title()` 方法（标题匹配备用方案）
   - 新增 `find_window()` 方法（统一流程入口）

**验证**：
- PID 有效性检查正确
- 能通过 PID 获取 TTY
- 能通过 PID 找到窗口

---

### 阶段 3：会话管理与流程整合（P0）

**目标**：实现通过 PID 查找窗口的核心逻辑

**文件修改**：
1. `src/processors/claude_code/locator.py`
   - 新增 `ClaudeWindowLocator` 类
   - 新增 `_is_pid_valid()` 方法
   - 新增 `_get_tty_by_pid()` 方法
   - 新增 `_find_by_pid()` 方法
   - 修改 `find_claude_window()` 内部调用新类

**验证**：
- PID 有效性检查正确
- 能通过 PID 获取 TTY
- 能通过 PID 找到窗口

---

### 阶段 4：统一流程整合 - PID 优先（P0）

**目标**：实现 PID 优先 + 新开终端的基础流程（不含 resume）

**文件修改**：
1. `src/processors/claude_code/locator.py`
   - 完善 `ClaudeWindowLocator.find_window()` 方法
   - 实现优先 PID，失败则开新会话的逻辑
   - 新增 `open_new_terminal()` 方法
   - 新增 `build_new_session_command()` 方法
   - 新增 `wait_for_claude_start()` 方法
   - 新增 `_start_new_session()` 方法

2. `src/processors/claude_code/__main__.py`
   - 修改 `find_target_window()` 实现，使用 `ClaudeWindowLocator`
   - 传入 `session` 参数

**验证**：
- 有 PID 时优先使用 PID 定位
- PID 失效时自动开启新会话
- 无 PID 时开启新会话

---

### 阶段 4：Claude Resume 恢复（P0）

**目标**：实现 `claude --resume` 恢复会话功能

**文件修改**：
1. `src/processors/claude_code/locator.py`
   - 新增 `build_resume_command()` 方法
   - 新增 `_resume_session()` 方法
   - 完善 `select_new_session_strategy()` 方法

2. `src/processors/claude_code/__main__.py`
   - 确保 resume 流程后的 PID 更新逻辑

**验证**：
- 有 SessionID 时使用 resume 恢复
- 能正确注入 `claude --resume` 命令
- 能等待并获取新 PID
- 能更新数据库中的 PID

---

### 阶段 5：统一流程优化（P0）

**目标**：心跳更新和过期清理

**文件修改**：
1. 新增 `src/services/session_heartbeat.py`
   - 心跳更新服务
   - 过期 PID 清理

**验证**：
- `last_heartbeat` 正确更新
- 过期会话能被识别

---

## 6. 验证计划（v3.0 简化版）

### 6.1 场景一验证（有 PID，有效）

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 确保数据库中有 `pid` 和 `consumer_session_id` | 数据存在 |
| 2 | 确认 PID 对应进程仍在运行 | 进程存在 |
| 3 | 发送测试消息 | 使用 PID 定位（日志显示 `method='pid'`） |
| 4 | 验证注入成功 | 消息被正确注入 |

---

### 6.2 场景二验证（有 PID，失效，有 SessionID）

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 确保数据库中有 `pid` 和 `consumer_session_id` | 数据存在 |
| 2 | 终止该 PID 对应的进程 | 进程已终止 |
| 3 | 发送测试消息 | 使用 `claude --resume` 恢复（日志显示 `method='resume'`） |
| 4 | 验证注入成功 | 消息被正确注入 |
| 5 | 查询数据库 | `pid` 已更新为新的 PID |

---

### 6.3 场景三验证（有 PID，失效，无 SessionID）

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 确保数据库中有 `pid`，但 `consumer_session_id` 为空 | 数据存在 |
| 2 | 终止该 PID 对应的进程 | 进程已终止 |
| 3 | 发送测试消息 | 新开终端，使用 `claude` 开启新会话（日志显示 `method='new'`） |
| 4 | 验证注入成功 | 消息被正确注入 |
| 5 | 查询数据库 | `pid` 已更新为新的 PID |

---

### 6.4 场景四验证（无会话）

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 关闭或删除现有会话 | 无活跃会话 |
| 2 | 发送测试消息 | 创建新会话，新开终端（日志显示 `method='new'`） |
| 3 | 查询数据库 | 新会话创建，且所有字段都已填充 |

---

### 6.5 场景五验证（Resume 失败，降级开新会话）

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 确保数据库中有 `pid` 和 `consumer_session_id` | 数据存在 |
| 2 | 终止该 PID 对应的进程 | 进程已终止 |
| 3 | 模拟终端打开失败（或超时） | Resume 失败 |
| 4 | 发送测试消息 | 降级到新开终端（日志显示降级链路） |
| 5 | 验证注入成功 | 消息被正确注入 |

---

## 7. 回滚计划（v3.0）

每个阶段实现后如果出现问题：

1. **阶段 1 问题**：回滚 `_capture_and_bind_consumer_session()` 修改
2. **阶段 2 问题**：回滚 `BaseRPABridge` 接口修改
3. **阶段 3-4 问题**：禁用 `ClaudeWindowLocator`，恢复原实现（标题定位）
4. **阶段 5 问题**：禁用 resume 功能，只保留 PID 和 new 两种策略
5. **阶段 6 问题**：禁用心跳功能，不影响核心流程

---

## 8. 风险评估（v3.0）

| 风险 | 影响 | 概率 | 缓解措施 |
|------|------|------|----------|
| 基类接口修改影响其他 RPA 实现 | 高 | 低 | 使用可选参数，保持向后兼容 |
| PID → TTY → 窗口映射在某些环境下不工作 | 中 | 中 | 有降级策略，失败时开新终端 |
| claude --resume 命令执行超时 | 中 | 低 | 有超时控制，超时后降级到 new |
| 新开终端窗口失败 | 中 | 低 | 先试 Terminal，失败试 iTerm2 |
| 废弃标题定位导致现有终端无法复用 | 中 | 中 | 保留标题定位作为临时回滚方案 |
| AppleScript 性能问题 | 低 | 低 | 控制超时，有重试机制 |

---

## 9. 变更记录

| 版本 | 日期 | 修改内容 |
|------|------|----------|
| 1.0 | 2026-03-26 | 初始版本 |
| 2.0 | 2026-03-26 | 新增 claude --resume 恢复会话逻辑 |
| 3.0 | 2026-03-26 | **废弃标题定位**，简化为 PID优先 + 新开终端策略 |
