---
title: CLI 模式路由方案设计（复用 RPA 架构）
source: docs/design/cli_mode_routing_design_20260401.md
type: design
status: completed
version: "2.0"
created: 2026-04-01
updated: 2026-04-01
owner: astra
project: astra_gateway
---

# CLI 模式路由方案设计（复用 RPA 架构）

> **核心观点**：RPA 的全套逻辑均可复用，唯一不同的是注入方式。本文档详细说明 CLI 模式如何复用现有架构。

---

## 1. RPA 模式完整流程分析

### 1.1 数据流向

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           RPA 模式完整流程                                    │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ① 飞书消息 → WebSocket Receiver → PostgreSQL (received_messages)           │
│                                                                             │
│  ② GatewaySession 创建                                                      │
│     ├── bot_id = 消息来源机器人                                              │
│     ├── chat_id = 消息来源会话                                               │
│     ├── consumer_id = claude_code                                           │
│     └── session_id = gw_sess_{uuid}                                         │
│                                                                             │
│  ③ RPA 进程轮询 DB                                                          │
│     ├── 过滤: status=pending, bot_id in effective_bot_ids                   │
│     └── 获取: message_id, text, bot_id, chat_id                             │
│                                                                             │
│  ④ 会话查询: _get_gateway_session(bot_id, chat_id)                          │
│     └── 返回: GatewaySession (含 pid, consumer_session_id)                  │
│                                                                             │
│  ⑤ 窗口定位: find_target_window(session)                                    │
│     ├── 优先: 通过 pid 定位终端窗口                                           │
│     ├── 备选: 通过 consumer_session_id 查找 jsonl 文件                       │
│     └── 返回: {found, app, window, tty, pid, session_id, method}            │
│                                                                             │
│  ⑥ 消息注入: inject_text(text, window_info)                                 │
│     ├── AppleScript 激活窗口                                                │
│     └── 剪贴板粘贴 + Enter                                                   │
│                                                                             │
│  ⑦ Session 绑定: on_injection_success(bot_id, chat_id, window_info)         │
│     ├── 捕获 consumer_session_id (Claude CLI session)                       │
│     ├── 更新 GatewaySession.consumer_session_id                              │
│     └── 更新 GatewaySession.pid                                              │
│                                                                             │
│  ⑧ AI 处理 → 输出到终端 → 用户在终端看到回复                                  │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 1.2 关键数据模型

```python
class GatewaySession(Base):
    # 路由绑定
    session_id = Column(String(64), unique=True)     # gw_sess_{uuid}
    bot_id = Column(String(64))                      # 机器人 ID
    chat_id = Column(String(128))                    # 飞书会话 ID
    consumer_id = Column(String(64))                 # claude_code

    # 消费者绑定
    consumer_session_id = Column(String(128))        # Claude CLI session UUID

    # 进程绑定
    pid = Column(Integer)                            # 终端进程 PID
```

### 1.3 路由机制核心

**问题**：如何知道 AI 回复应该发送到哪个 chat_id？

**答案**：通过 `bot_id + chat_id` 查询 `GatewaySession`，获取所有路由信息。

```python
# 查询路由信息
session = db.query(GatewaySession).filter(
    GatewaySession.bot_id == bot_id,
    GatewaySession.chat_id == chat_id,
    GatewaySession.consumer_id == "claude_code",
    GatewaySession.status == "active"
).first()

# 路由信息
session.bot_id       # → 发送到哪个机器人
session.chat_id      # → 发送到哪个飞书会话
session.consumer_session_id  # → CLI --resume 参数
```

---

## 2. CLI 模式：完全复用 RPA 架构

### 2.1 复用对照表

| 步骤 | RPA 模式 | CLI 模式 | 是否复用 | 说明 |
|------|----------|----------|----------|------|
| ① 消息接收 | WebSocket → DB | WebSocket → DB | ✅ 完全复用 | 无变化 |
| ② GatewaySession 创建 | DB 存储 | DB 存储 | ✅ 完全复用 | 无变化 |
| ③ 消息拉取 | RPA 轮询 DB | CLI Worker 轮询 DB | ✅ 复用逻辑 | 查询条件相同 |
| ④ 会话查询 | `_get_gateway_session()` | `_get_gateway_session()` | ✅ 完全复用 | 同一个方法 |
| ⑤ 窗口定位 | `find_target_window()` | **不需要** | ⚠️ 跳过 | CLI 无需窗口 |
| ⑥ 消息注入 | 剪贴板 + AppleScript | subprocess + stdin | ❌ **唯一区别** | 注入方式不同 |
| ⑦ Session 绑定 | `on_injection_success()` | `on_execution_success()` | ✅ 复用逻辑 | 绑定机制相同 |
| ⑧ AI 输出捕获 | 终端显示（不可捕获） | JSONL 文件解析 | ⚠️ 不同 | CLI 可捕获输出 |

### 2.2 CLI 模式完整流程

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           CLI 模式完整流程                                    │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ① 飞书消息 → WebSocket Receiver → PostgreSQL (received_messages)           │
│     └── 【完全复用 RPA】                                                     │
│                                                                             │
│  ② GatewaySession 创建                                                      │
│     └── 【完全复用 RPA】                                                     │
│                                                                             │
│  ③ CLI Worker 轮询 DB                                                       │
│     ├── 查询条件: status=pending, bot_id in effective_bot_ids               │
│     ├── 【复用 RPA 的 get_unprocessed_messages()】                           │
│     └── 获取: message_id, text, bot_id, chat_id                             │
│                                                                             │
│  ④ 会话查询: _get_gateway_session(bot_id, chat_id)                          │
│     ├── 【完全复用 RPA】                                                     │
│     └── 返回: GatewaySession (含 consumer_session_id)                       │
│                                                                             │
│  ⑤ [跳过窗口定位] - CLI 模式不需要                                           │
│                                                                             │
│  ⑥ 消息执行: execute_cli(text, consumer_session_id)                         │
│     ├── 【唯一区别】                                                         │
│     ├── 构建 CLI 命令:                                                       │
│     │   ├── 首次: claude -p "{text}"                                        │
│     │   └── 恢复: claude -p "{text}" --resume {consumer_session_id}          │
│     ├── 执行: subprocess.run(cmd, capture_output=True)                       │
│     └── 返回: (success, output, new_session_id)                              │
│                                                                             │
│  ⑦ Session 绑定: on_execution_success(bot_id, chat_id, new_session_id)      │
│     ├── 【复用 RPA 的绑定逻辑】                                               │
│     ├── 首次对话: 绑定 consumer_session_id                                   │
│     └── 后续对话: 保持 consumer_session_id 不变                               │
│                                                                             │
│  ⑧ 输出解析 → 飞书推送                                                       │
│     ├── 解析 CLI stdout 或 JSONL 文件                                        │
│     └── 调用 SenderService 推送到 chat_id                                    │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. 详细设计

### 3.1 CLI Worker 架构

```python
# src/processors/claude_code/cli_worker.py
"""
Claude Code CLI Worker

复用 RPA 架构，仅替换注入方式。
"""

import asyncio
import subprocess
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from src.core.database import get_db_session
from src.models.gateway_session import GatewaySession
from src.processors.base_rpa import BaseRPABridge  # 复用基类
from src.services.sender_service import SenderService

logger = logging.getLogger(__name__)


@dataclass
class CLIResult:
    """CLI 执行结果"""
    success: bool
    output: str
    new_session_id: Optional[str] = None
    error: Optional[str] = None


class ClaudeCLIWorker(BaseRPABridge):
    """
    Claude Code CLI Worker

    继承 BaseRPABridge，复用：
    - 消息轮询逻辑
    - 会话查询逻辑
    - Session 绑定逻辑

    仅替换：
    - 注入方式：subprocess 替代剪贴板
    - 输出捕获：stdout/JSONL 替代终端
    """

    def __init__(self):
        # 调用父类构造，复用消息轮询架构
        super().__init__(
            name="claude_cli",
            poll_interval=5,
            consumer_id="claude_code"
        )
        self.sender = SenderService()

    # === 抽象方法实现 ===

    def find_target_window(self, session=None) -> dict:
        """CLI 模式不需要窗口定位"""
        # 返回一个虚拟的"窗口"，表示 CLI 已就绪
        return {
            'found': True,
            'method': 'cli',
            'message': 'CLI mode ready'
        }

    def inject_text(self, text: str, window_info: dict = None) -> Tuple[bool, str]:
        """CLI 模式的"注入"就是执行命令"""
        # 这个方法在 CLI 模式下不直接使用
        # 我们使用 execute_cli() 替代
        return True, "CLI mode"

    # === CLI 特有逻辑 ===

    def execute_cli(
        self,
        text: str,
        consumer_session_id: str = None,
        timeout: int = 300
    ) -> CLIResult:
        """
        执行 Claude CLI 命令

        Args:
            text: 用户消息
            consumer_session_id: Claude CLI session ID（用于 --resume）
            timeout: 超时时间（秒）

        Returns:
            CLIResult: 执行结果
        """
        import json
        import re

        # 构建命令
        cmd = ["claude", "-p", text]
        if consumer_session_id:
            cmd.extend(["--resume", consumer_session_id])

        logger.info(f"Executing: claude -p ... {'--resume' if consumer_session_id else ''}")

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout
            )

            output = result.stdout

            # 从输出中提取 session_id
            # Claude CLI 会在输出中包含 session 信息
            new_session_id = self._extract_session_id(output)

            if result.returncode == 0:
                return CLIResult(
                    success=True,
                    output=output,
                    new_session_id=new_session_id
                )
            else:
                return CLIResult(
                    success=False,
                    output=output,
                    error=result.stderr,
                    new_session_id=new_session_id
                )

        except subprocess.TimeoutExpired:
            return CLIResult(
                success=False,
                output="",
                error=f"CLI timeout after {timeout}s"
            )
        except Exception as e:
            return CLIResult(
                success=False,
                output="",
                error=str(e)
            )

    def _extract_session_id(self, output: str) -> Optional[str]:
        """从 CLI 输出中提取 session_id"""
        import re

        # Claude CLI 输出格式：
        # Session ID: xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
        # 或在 JSONL 中: {"session_id": "xxx", ...}

        # 尝试匹配 UUID 格式
        uuid_pattern = r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})'
        match = re.search(uuid_pattern, output, re.IGNORECASE)
        if match:
            return match.group(1)

        return None

    # === 复用 RPA 的消息处理流程 ===

    def process_message(self, message: dict) -> bool:
        """
        处理单条消息

        复用 RPA 的流程，仅替换注入方式
        """
        message_id = message.get("message_id")
        text = message.get("text", "").strip()
        bot_id = message.get("bot_id")
        chat_id = message.get("chat_id")

        if not text:
            self.mark_as_processed(message_id)
            return True

        # ① 查询 GatewaySession（复用 RPA）
        session = self._get_gateway_session(bot_id, chat_id)

        # ② 获取 consumer_session_id
        consumer_session_id = None
        if session:
            consumer_session_id = session.consumer_session_id

        # ③ 执行 CLI（替代 RPA 的注入）
        result = self.execute_cli(text, consumer_session_id)

        if result.success:
            # ④ 绑定 Session（复用 RPA 逻辑）
            self._bind_consumer_session(
                bot_id, chat_id, result.new_session_id
            )

            # ⑤ 推送输出到飞书
            self._push_output(bot_id, chat_id, result.output)

            # ⑥ 标记消息已处理
            self.mark_as_processed(message_id)

            logger.info(f"Message {message_id} processed successfully")
            return True
        else:
            logger.error(f"CLI execution failed: {result.error}")
            # 标记消息已处理（避免重复处理）
            self.mark_as_processed(message_id)
            return False

    def _bind_consumer_session(
        self,
        bot_id: str,
        chat_id: str,
        new_session_id: str
    ) -> None:
        """
        绑定 consumer_session_id

        【复用 RPA 的 on_injection_success 逻辑】
        """
        if not new_session_id or not bot_id or not chat_id:
            return

        try:
            with get_db_session() as db:
                session = db.query(GatewaySession).filter(
                    GatewaySession.bot_id == bot_id,
                    GatewaySession.chat_id == chat_id,
                    GatewaySession.consumer_id == self.consumer_id,
                    GatewaySession.status == "active"
                ).first()

                if session and not session.consumer_session_id:
                    # 首次绑定
                    session.consumer_session_id = new_session_id
                    db.commit()
                    logger.info(
                        f"Bound consumer_session {new_session_id} "
                        f"to gateway_session {session.session_id}"
                    )
        except Exception as e:
            logger.error(f"Session binding failed: {e}")

    def _push_output(self, bot_id: str, chat_id: str, output: str) -> None:
        """
        推送 CLI 输出到飞书

        【复用 SenderService】
        """
        if not output or not bot_id or not chat_id:
            return

        try:
            # 截断过长输出
            max_length = 4000
            if len(output) > max_length:
                output = output[:max_length] + "\n... (输出已截断)"

            # 发送卡片消息
            self.sender.send_card(
                bot_id=bot_id,
                chat_id=chat_id,
                title="AI 回复",
                content=output
            )
            logger.info(f"Output pushed to chat {chat_id}")
        except Exception as e:
            logger.error(f"Failed to push output: {e}")


if __name__ == "__main__":
    worker = ClaudeCLIWorker()
    worker.monitor()
```

### 3.2 路由信息流转

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           路由信息流转                                        │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  飞书消息到达                                                                 │
│  ┌───────────────────────────────────────────────────────────────────┐      │
│  │ {                                                                 │      │
│  │   "bot_id": "astra",                                              │      │
│  │   "chat_id": "oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",               │      │
│  │   "text": "帮我分析一下代码",                                       │      │
│  │   "sender_id": "ou_xxx"                                           │      │
│  │ }                                                                 │      │
│  └───────────────────────────────────────────────────────────────────┘      │
│                              │                                              │
│                              ▼                                              │
│  GatewaySession 创建                                                         │
│  ┌───────────────────────────────────────────────────────────────────┐      │
│  │ session_id: gw_sess_a19cbeb2f01d4254                              │      │
│  │ bot_id: astra                                                     │      │
│  │ chat_id: oc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx                      │      │
│  │ consumer_id: claude_code                                          │      │
│  │ consumer_session_id: NULL  ← 首次为空                              │      │
│  └───────────────────────────────────────────────────────────────────┘      │
│                              │                                              │
│                              ▼                                              │
│  CLI Worker 查询消息                                                         │
│  ┌───────────────────────────────────────────────────────────────────┐      │
│  │ SELECT * FROM received_messages                                   │      │
│  │ WHERE status = 'pending'                                          │      │
│  │   AND bot_id = 'astra'                                            │      │
│  │ ORDER BY created_at ASC LIMIT 1                                   │      │
│  └───────────────────────────────────────────────────────────────────┘      │
│                              │                                              │
│                              ▼                                              │
│  CLI 执行                                                                    │
│  ┌───────────────────────────────────────────────────────────────────┐      │
│  │ # 首次对话                                                         │      │
│  │ $ claude -p "帮我分析一下代码"                                      │      │
│  │                                                                    │      │
│  │ # 输出包含 session_id                                              │      │
│  │ Session ID: 3c7e8f2a-1b4d-4e5f-9c8a-7b6c5d4e3f2a                  │      │
│  │ [AI 回复内容...]                                                    │      │
│  └───────────────────────────────────────────────────────────────────┘      │
│                              │                                              │
│                              ▼                                              │
│  Session 绑定                                                                │
│  ┌───────────────────────────────────────────────────────────────────┐      │
│  │ UPDATE gateway_sessions                                            │      │
│  │ SET consumer_session_id = '3c7e8f2a-1b4d-4e5f-9c8a-7b6c5d4e3f2a' │      │
│  │ WHERE bot_id = 'astra'                                             │      │
│  │   AND chat_id = 'oc_d723d73f...'                                   │      │
│  │   AND consumer_session_id IS NULL                                  │      │
│  └───────────────────────────────────────────────────────────────────┘      │
│                              │                                              │
│                              ▼                                              │
│  后续对话                                                                    │
│  ┌───────────────────────────────────────────────────────────────────┐      │
│  │ # 查询到 consumer_session_id                                       │      │
│  │ session.consumer_session_id = '3c7e8f2a-...'                       │      │
│  │                                                                    │      │
│  │ # 使用 --resume                                                    │      │
│  │ $ claude -p "继续分析" --resume 3c7e8f2a-1b4d-...                  │      │
│  └───────────────────────────────────────────────────────────────────┘      │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. 与现有系统的集成

### 4.1 模块关系

```
src/
├── core/
│   ├── database.py              # 数据库连接
│   └── message_bus.py           # 消息总线（复用）
│
├── models/
│   └── gateway_session.py       # 会话模型（复用）
│
├── processors/
│   ├── base_rpa.py              # 【复用】基类，提供消息轮询、会话查询
│   │
│   ├── claude_code/
│   │   ├── __main__.py          # RPA 入口（现有）
│   │   ├── locator.py           # 窗口定位（RPA 专用）
│   │   ├── session_capture.py   # Session 捕获（RPA 专用）
│   │   │
│   │   └── cli_worker.py        # 【新增】CLI Worker（复用 base_rpa）
│   │
│   └── antigravity/
│       └── ...
│
└── services/
    └── sender_service.py        # 【复用】消息发送服务
```

### 4.2 启动方式

```bash
# RPA 模式（现有）
python -m src.processors.claude_code

# CLI 模式（新增）
python -m src.processors.claude_code.cli_worker
```

### 4.3 配置选择

```python
# .env
CONSUMER_MODE=cli  # 或 rpa

# 启动脚本中根据配置选择
import os

mode = os.getenv("CONSUMER_MODE", "rpa")

if mode == "cli":
    from src.processors.claude_code.cli_worker import ClaudeCLIWorker
    worker = ClaudeCLIWorker()
else:
    from src.processors.claude_code import ClaudeRPABridge
    worker = ClaudeRPABridge()

worker.monitor()
```

---

## 5. 关键问题解答

### Q1: CLI 模式下，如何知道回复发送到哪个 chat_id？

**A**: 通过 `bot_id + chat_id` 查询 `GatewaySession`。

```python
# CLI Worker 处理消息时
message = {
    "bot_id": "astra",
    "chat_id": "oc_xxx",
    "text": "用户消息"
}

# ① 查询 GatewaySession
session = self._get_gateway_session(message["bot_id"], message["chat_id"])

# ② 获取 consumer_session_id（用于 --resume）
consumer_session_id = session.consumer_session_id if session else None

# ③ 执行 CLI
result = self.execute_cli(message["text"], consumer_session_id)

# ④ 推送回复时，使用消息中的 bot_id 和 chat_id
self._push_output(message["bot_id"], message["chat_id"], result.output)
```

### Q2: consumer_session_id 如何获取和绑定？

**A**: 从 CLI 输出中提取，绑定到 GatewaySession。

```python
# 首次对话
result = self.execute_cli("用户消息", None)
# CLI 返回: Session ID: 3c7e8f2a-...
new_session_id = self._extract_session_id(result.output)

# 绑定到 GatewaySession
session.consumer_session_id = new_session_id
db.commit()

# 后续对话
session = self._get_gateway_session(bot_id, chat_id)
result = self.execute_cli("继续", session.consumer_session_id)
```

### Q3: 多用户并发时，如何保证路由正确？

**A**: 每条消息都携带 `bot_id + chat_id`，这是唯一的路由标识。

```python
# 用户 A 的消息
message_a = {"bot_id": "astra", "chat_id": "oc_aaa", ...}

# 用户 B 的消息
message_b = {"bot_id": "astra", "chat_id": "oc_bbb", ...}

# 查询 GatewaySession 时，根据各自的 chat_id 获取各自的 session
session_a = self._get_gateway_session("astra", "oc_aaa")  # → session_a
session_b = self._get_gateway_session("astra", "oc_bbb")  # → session_b

# CLI 执行时，各自使用各自的 consumer_session_id
# 推送时，各自推送到各自的 chat_id
```

---

## 6. 实施计划

### Phase 1：CLI Worker 核心实现（2天）

| 任务 | 产出 |
|------|------|
| 创建 `cli_worker.py` | 继承 BaseRPABridge |
| 实现 `execute_cli()` | subprocess 调用 |
| 实现 `_extract_session_id()` | 从输出提取 session |
| 实现 `_push_output()` | 调用 SenderService |

### Phase 2：集成测试（1天）

| 任务 | 验收标准 |
|------|----------|
| 首次对话 | consumer_session_id 正确绑定 |
| 后续对话 | --resume 正确恢复 |
| 多用户并发 | 路由不串 |
| 飞书推送 | 消息发送到正确的 chat_id |

### Phase 3：切换与监控（1天）

| 任务 | 产出 |
|------|------|
| 配置切换机制 | CONSUMER_MODE 环境变量 |
| 启动脚本更新 | 统一入口 |
| 监控指标 | 执行成功率、延迟 |

---

## 7. 总结

**核心结论**：CLI 模式可以完全复用 RPA 的架构，唯一需要替换的是注入方式。

| 组件 | RPA 模式 | CLI 模式 | 复用状态 |
|------|----------|----------|----------|
| 消息接收 | WebSocket → DB | WebSocket → DB | ✅ 完全复用 |
| 消息轮询 | BaseRPABridge | BaseRPABridge | ✅ 完全复用 |
| 会话查询 | `_get_gateway_session()` | `_get_gateway_session()` | ✅ 完全复用 |
| Session 绑定 | `on_injection_success()` | `_bind_consumer_session()` | ✅ 逻辑复用 |
| 路由信息 | bot_id + chat_id | bot_id + chat_id | ✅ 完全复用 |
| 注入方式 | 剪贴板 + AppleScript | subprocess + stdin | ❌ 替换 |
| 输出捕获 | 终端（不可捕获） | stdout/JSONL | ❌ 新增 |

**实施关键**：
1. 创建 `ClaudeCLIWorker` 继承 `BaseRPABridge`
2. 实现 `execute_cli()` 替代 `inject_text()`
3. 从 CLI 输出提取 `consumer_session_id`
4. 推送时使用消息中的 `bot_id` 和 `chat_id`

---

## 8. CLI 实测结论（2026-04-01）

### 8.1 错误 csid 检测

```bash
# 非法格式
claude -p "test" --resume "wrong-csid-12345"
→ Error: Session IDs must be in UUID format
→ EXIT_CODE: error

# 不存在的 UUID
claude -p "test" --resume "00000000-0000-0000-0000-000000000000"
→ No conversation found with session ID: 00000000-...
→ EXIT_CODE: 1
```

**结论**：错误 csid 可通过 `returncode != 0` 判断，无需预检查 jsonl 文件。

### 8.2 Resume vs New 返回值对比

| 模式 | 命令 | 返回 session_id |
|------|------|-----------------|
| New | `claude -p "hello"` | 新 UUID |
| Resume | `claude -p "continue" --resume {csid}` | **相同 UUID** |

**结论**：Resume 成功返回相同的 session_id。

### 8.3 CLI vs RPA 效率对比

| 场景 | RPA 模式 | CLI 模式 |
|------|----------|----------|
| resume 失败处理 | 开第二个窗口 + 走两次流程 | 进程退出 + 立即重试 |
| 资源消耗 | 两个终端窗口 | 无额外窗口 |
| 时间消耗 | 数秒（两次 RPA） | 秒级（立即切换） |
| 预检查必要性 | **必须**（避免浪费） | **不需要** |

---

## 9. 简化后的核心逻辑

### 9.1 execute_cli 方法

```python
def execute_cli(self, text: str, csid: str = None) -> CLIResult:
    """
    执行 Claude CLI 命令

    Args:
        text: 用户消息
        csid: consumer_session_id（用于 --resume），None 表示新开会话
    """
    cmd = ["claude", "-p", text, "--output-format", "json"]
    if csid:
        cmd.extend(["--resume", csid])

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

    if result.returncode != 0:
        return CLIResult(success=False, error=result.stderr or result.stdout)

    data = json.loads(result.stdout)
    return CLIResult(
        success=True,
        output=data.get("result"),
        session_id=data.get("session_id")
    )
```

### 9.2 process_message 方法

```python
def process_message(self, message: dict) -> bool:
    """处理单条消息"""
    session = self._get_gateway_session(bot_id, chat_id)
    existing_csid = session.consumer_session_id if session else None

    # 1. 有 csid 就尝试 resume
    if existing_csid:
        result = self.execute_cli(text, existing_csid)
        if result.success:
            self._push_output(bot_id, chat_id, result.output)
            return True  # resume 成功，csid 不变

    # 2. 无 csid 或 resume 失败，新开会话
    result = self.execute_cli(text, None)
    if result.success:
        if result.session_id:
            self._bind_consumer_session(bot_id, chat_id, result.session_id)
        self._push_output(bot_id, chat_id, result.output)
        return True

    return False
```

### 9.3 CSID 更新规则

| 场景 | 是否更新 CSID |
|------|---------------|
| 使用 `--resume` 成功 | ❌ 不更新 |
| 未使用 `--resume` 成功 | ✅ 绑定/更新 |

**简化逻辑**：自己知道是否传了 `--resume`，无需判断返回值。