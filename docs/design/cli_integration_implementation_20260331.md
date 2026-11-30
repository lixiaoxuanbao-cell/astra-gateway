---
title: CLI 模式集成实施方案
source: docs/design/cli_integration_implementation_20260331.md
type: design
status: active
version: "1.0"
created: 2026-03-31
updated: 2026-03-31
owner: astra
project: astra_gateway
---

# CLI 模式集成实施方案

## 0. 背景与决策

基于《CCT 与 Astra Gateway 整合方案》（cct_integration_proposal_20260328.md），已确定采用**方案 C**：提取 CCT 核心能力，集成到 Gateway。

**核心决策：**
- 放弃 PTY 进程池，采用 CLI 模式作为执行引擎
- 提取 JSONL 解析能力，用 Python 重写
- 保留 CCT React 前端作为 Web UI 基础

**本文档聚焦：** 详尽的实施步骤和技术方案。

---

## 1. 架构分层与职责边界

### 1.1 平台层 vs 消费者层

```
┌─────────────────────────────────────────────────────────────────────┐
│                         平台层（Astra Core）                         │
│  ─────────────────────────────────────────────────────────────────  │
│  • 消息路由（Channel → Consumer）                                    │
│  • 会话管理（GatewaySession 绑定）                                   │
│  • 认证授权（JWT + API Key）                                         │
│  • 渠道适配（飞书/钉钉/Web UI）                                      │
│  • API 网关（REST + WebSocket + MCP）                                │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      消费者层（Consumer Adapter）                     │
│  ─────────────────────────────────────────────────────────────────  │
│  Claude Code Consumer:                                              │
│  • CLI Worker（进程调度）                                            │
│  • JSONL Parser（会话解析）      ← Claude 消费者独有                  │
│  • Session Sync（回复推送）                                          │
│  • consumer_session_id 绑定                                          │
│                                                                      │
│  Antigravity Consumer:                                              │
│  • IDE RPA（窗口定位）                                               │
│  • 不同实现...                                                       │
│                                                                      │
│  Cursor Consumer:                                                   │
│  • 待规划...                                                         │
└─────────────────────────────────────────────────────────────────────┘
```

**关键原则：**
- **JSONL Parser 是 Claude 消费者独有功能**，不放入平台层
- **平台层不感知消费者内部实现**
- **消费者通过标准接口与平台交互**

### 1.2 渠道规划

```
渠道（Channel）= 消息入口/出口

┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   飞书群     │     │   飞书私聊   │     │   Web UI     │
│  (Feishu)    │     │  (Feishu)    │     │  (WebApp)    │
└──────┬───────┘     └──────┬───────┘     └──────┬───────┘
       │                    │                    │
       └────────────────────┼────────────────────┘
                            │
                            ▼
              ┌─────────────────────────┐
              │   Channel Router        │
              │   (平台层)              │
              └─────────────────────────┘
                            │
                            ▼
              ┌─────────────────────────┐
              │   Consumer Resolver     │
              │   bot_id → consumer_id  │
              └─────────────────────────┘
```

**渠道类型：**

| 渠道代码 | 渠道名称 | 消息入口 | 消息出口 | 实现状态 |
|---------|---------|---------|---------|---------|
| 1 | 飞书群 | WebSocket | API/MCP | ✅ 已实现 |
| 2 | 飞书私聊 | WebSocket | API/MCP | ✅ 已实现 |
| 3 | Web UI | HTTP API | WebSocket | 📝 本方案新增 |

### 1.3 目录结构规划

```
src/
├── core/                          # 平台层
│   ├── database.py
│   ├── message_router.py
│   ├── session_store.py
│   └── channel_router.py          # 新增：渠道路由
│
├── services/
│   ├── channels/                  # 平台层：渠道适配
│   │   ├── base/
│   │   │   └── channel_adapter.py
│   │   ├── feishu/                # 飞书渠道
│   │   │   ├── sender.py
│   │   │   ├── receiver.py
│   │   │   └── ws_message_handler.py
│   │   └── webapp/                # 新增：Web UI 渠道
│   │       ├── __init__.py
│   │       ├── sender.py          # WebSocket 推送
│   │       └── receiver.py        # HTTP 接收
│   │
│   ├── consumers/                 # 平台层：消费者适配接口
│   │   ├── base_adapter.py        # 消费者适配器基类
│   │   └── consumer_resolver.py
│   │
├── processors/                    # 消费者层：具体实现
│   ├── base_rpa.py                # 平台层：RPA 基类
│   │
│   ├── claude_code/               # Claude 消费者（本方案重点）
│   │   ├── __init__.py
│   │   ├── __main__.py            # RPA 入口（现有）
│   │   ├── locator.py             # 窗口定位（现有）
│   │   ├── session_capture.py     # 会话捕获（现有）
│   │   ├── jsonl_parser.py        # 新增：JSONL 解析器
│   │   ├── cli_worker.py          # 新增：CLI Worker
│   │   └── session_sync.py        # 新增：会话同步服务
│   │
│   └── antigravity/               # Antigravity 消费者
│       └── ...
│
├── api/
│   └── v1/
│       ├── sessions.py            # 新增：会话 API
│       └── webapp.py              # 新增：Web UI API
│
└── webapp/                        # 新增：前端项目
    └── dashboard/                 # React SPA
```

---

## 2. Phase 1: 会话解析（JSONL Parser）

### 2.1 目标

解析 Claude CLI 产生的 JSONL 会话文件，提取结构化数据供后续使用。

**重要：这是 Claude 消费者独有功能，放在 `src/processors/claude_code/` 目录下。**

### 2.2 JSONL 事件类型（实测）

基于实测，Claude CLI JSONL 格式：

```jsonl
{"type":"system","subtype":"init","session_id":"xxx","cwd":"/path","model":"claude-sonnet-4-6"}
{"type":"user","content":"用户消息内容"}
{"type":"assistant","content":"AI 回复内容","tool_calls":[...]}
{"type":"tool_use","name":"Read","input":{...}}
{"type":"tool_result","tool_use_id":"xxx","content":"工具执行结果"}
{"type":"error","message":"错误信息"}
```

### 2.3 解析器实现

```python
# src/processors/claude_code/jsonl_parser.py
"""
Claude Code JSONL 会话解析器

职责：
1. 解析 JSONL 文件，提取结构化事件
2. 提供便捷方法获取对话内容
3. 支持增量解析（检测新内容）

注意：这是 Claude 消费者独有功能，不属于平台层。
"""

from dataclasses import dataclass, field
from typing import Optional, List, Iterator
from pathlib import Path
from datetime import datetime
import json
import logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JSONLEvent:
    """JSONL 事件结构（不可变）"""
    event_type: str
    session_id: Optional[str] = None
    role: Optional[str] = None  # user, assistant, system
    content: Optional[str] = None
    tool_name: Optional[str] = None
    tool_input: Optional[dict] = None
    tool_result: Optional[str] = None
    error: Optional[str] = None
    timestamp: Optional[datetime] = None
    raw: dict = field(default_factory=dict, repr=False)


class JSONLParser:
    """
    Claude Code JSONL 解析器

    使用示例：
        parser = JSONLParser("session-uuid")
        events = parser.parse_events()
        latest_reply = parser.get_latest_assistant_message()
    """

    # 项目目录基础路径
    PROJECTS_BASE = Path.home() / ".claude" / "projects"

    def __init__(self, session_id: str, projects_base: Path = None):
        """
        Args:
            session_id: Claude 会话 ID（consumer_session_id）
            projects_base: 可选，项目目录基础路径（用于测试）
        """
        if not session_id:
            raise ValueError("session_id is required")

        self.session_id = session_id
        self.projects_base = projects_base or self.PROJECTS_BASE
        self._jsonl_path: Optional[Path] = None

    def find_jsonl_path(self) -> Path:
        """
        查找会话 JSONL 文件

        文件位置：~/.claude/projects/-Users-{user}-{project}/{session_id}.jsonl

        Returns:
            JSONL 文件路径

        Raises:
            FileNotFoundError: 会话文件不存在
        """
        if self._jsonl_path and self._jsonl_path.exists():
            return self._jsonl_path

        # 遍历项目目录查找
        for project_dir in self.projects_base.iterdir():
            if not project_dir.is_dir():
                continue
            jsonl_file = project_dir / f"{self.session_id}.jsonl"
            if jsonl_file.exists():
                self._jsonl_path = jsonl_file
                logger.debug(f"Found JSONL: {jsonl_file}")
                return jsonl_file

        raise FileNotFoundError(
            f"Session JSONL not found: {self.session_id} "
            f"(searched in {self.projects_base})"
        )

    def parse_events(self, since_position: int = 0) -> List[JSONLEvent]:
        """
        解析所有事件

        Args:
            since_position: 从指定字节位置开始解析（用于增量）

        Returns:
            事件列表
        """
        events = []
        path = self.find_jsonl_path()

        with open(path, 'r', encoding='utf-8') as f:
            if since_position > 0:
                f.seek(since_position)

            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue

                try:
                    raw = json.loads(line)
                    event = self._parse_event(raw)
                    if event:
                        events.append(event)
                except json.JSONDecodeError as e:
                    logger.warning(
                        f"JSONL parse error at line {line_num}: {e}"
                    )
                    continue

        return events

    def _parse_event(self, raw: dict) -> Optional[JSONLEvent]:
        """解析单个事件"""
        event_type = raw.get("type", "unknown")

        # 提取公共字段
        session_id = raw.get("session_id")

        # 根据类型提取特定字段
        role = None
        content = None
        tool_name = None
        tool_input = None
        tool_result = None
        error = None

        if event_type == "user":
            role = "user"
            content = raw.get("content", "")

        elif event_type == "assistant":
            role = "assistant"
            # content 可能在 message.content 或直接在 content
            if "message" in raw:
                content = raw["message"].get("content", "")
            else:
                content = raw.get("content", "")

        elif event_type == "system":
            role = "system"
            content = raw.get("content", "")

        elif event_type == "tool_use":
            tool_name = raw.get("name")
            tool_input = raw.get("input", {})

        elif event_type == "tool_result":
            tool_name = raw.get("name")
            tool_result = raw.get("content", "")

        elif event_type == "error":
            error = raw.get("message", str(raw))

        # 时间戳
        timestamp = None
        if "timestamp" in raw:
            try:
                timestamp = datetime.fromisoformat(raw["timestamp"])
            except (ValueError, TypeError):
                pass

        return JSONLEvent(
            event_type=event_type,
            session_id=session_id or self.session_id,
            role=role,
            content=content,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_result=tool_result,
            error=error,
            timestamp=timestamp,
            raw=raw
        )

    def get_latest_assistant_message(self) -> Optional[str]:
        """
        获取最新的 AI 回复内容

        Returns:
            AI 回复文本，如果不存在返回 None
        """
        events = self.parse_events()
        for event in reversed(events):
            if event.role == "assistant" and event.content:
                return event.content
        return None

    def get_conversation_history(self, limit: int = 50) -> List[dict]:
        """
        获取对话历史

        Args:
            limit: 最大消息数

        Returns:
            [{"role": "user/assistant", "content": "..."}, ...]
        """
        events = self.parse_events()
        history = []

        for event in events:
            if event.role in ("user", "assistant") and event.content:
                history.append({
                    "role": event.role,
                    "content": event.content,
                    "timestamp": event.timestamp.isoformat() if event.timestamp else None
                })

        return history[-limit:]

    def get_file_size(self) -> int:
        """获取 JSONL 文件大小（用于增量检测）"""
        path = self.find_jsonl_path()
        return path.stat().st_size

    def parse_incremental(self, last_position: int) -> tuple[List[JSONLEvent], int]:
        """
        增量解析

        Args:
            last_position: 上次解析的位置

        Returns:
            (新事件列表, 当前位置)
        """
        events = self.parse_events(since_position=last_position)
        current_position = self.get_file_size()
        return events, current_position
```

### 2.4 单元测试

```python
# tests/processors/claude_code/test_jsonl_parser.py

import pytest
from pathlib import Path
import json
import tempfile

from src.processors.claude_code.jsonl_parser import JSONLParser, JSONLEvent


class TestJSONLParser:

    @pytest.fixture
    def sample_jsonl(self, tmp_path: Path):
        """创建测试用 JSONL 文件"""
        session_id = "test-session-001"
        project_dir = tmp_path / "-Users-test-project"
        project_dir.mkdir(parents=True)
        jsonl_path = project_dir / f"{session_id}.jsonl"

        events = [
            {"type": "system", "subtype": "init", "session_id": session_id},
            {"type": "user", "content": "你好"},
            {"type": "assistant", "content": "你好！有什么可以帮助你的？"},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/tmp/test.py"}},
            {"type": "tool_result", "tool_use_id": "xxx", "content": "文件内容..."},
            {"type": "assistant", "content": "我已经读取了文件，这是分析结果..."},
        ]

        with open(jsonl_path, 'w') as f:
            for event in events:
                f.write(json.dumps(event) + '\n')

        return tmp_path, session_id

    def test_find_jsonl_path(self, sample_jsonl):
        """测试文件查找"""
        base_path, session_id = sample_jsonl
        parser = JSONLParser(session_id, projects_base=base_path)

        path = parser.find_jsonl_path()
        assert path.exists()
        assert session_id in str(path)

    def test_parse_events(self, sample_jsonl):
        """测试事件解析"""
        base_path, session_id = sample_jsonl
        parser = JSONLParser(session_id, projects_base=base_path)

        events = parser.parse_events()

        assert len(events) == 6
        assert events[0].event_type == "system"
        assert events[1].role == "user"
        assert events[1].content == "你好"

    def test_get_latest_assistant_message(self, sample_jsonl):
        """测试获取最新回复"""
        base_path, session_id = sample_jsonl
        parser = JSONLParser(session_id, projects_base=base_path)

        message = parser.get_latest_assistant_message()

        assert message == "我已经读取了文件，这是分析结果..."

    def test_get_conversation_history(self, sample_jsonl):
        """测试对话历史"""
        base_path, session_id = sample_jsonl
        parser = JSONLParser(session_id, projects_base=base_path)

        history = parser.get_conversation_history()

        assert len(history) == 4  # 2 user + 2 assistant
        assert history[0]["role"] == "user"

    def test_incremental_parse(self, sample_jsonl):
        """测试增量解析"""
        base_path, session_id = sample_jsonl
        parser = JSONLParser(session_id, projects_base=base_path)

        # 第一次解析
        events1, pos1 = parser.parse_incremental(0)
        assert len(events1) == 6

        # 追加新事件
        jsonl_path = parser.find_jsonl_path()
        with open(jsonl_path, 'a') as f:
            f.write(json.dumps({"type": "user", "content": "新问题"}) + '\n')
            f.write(json.dumps({"type": "assistant", "content": "新回复"}) + '\n')

        # 增量解析
        events2, pos2 = parser.parse_incremental(pos1)
        assert len(events2) == 2
        assert pos2 > pos1

    def test_file_not_found(self):
        """测试文件不存在"""
        parser = JSONLParser("non-existent-session")
        with pytest.raises(FileNotFoundError):
            parser.find_jsonl_path()
```

### 2.5 验收标准

- [x] JSONLParser 类实现完成
- [ ] 单元测试通过
- [ ] 能解析现有会话 JSONL 文件
- [ ] 提取用户消息和 AI 回复
- [ ] 支持增量解析

---

## 3. Phase 2: 自动回复推送（Session Sync Service）

### 3.1 目标

替代当前 AI 主动调用 MCP 发送消息的方式，改为后台服务监听会话输出并自动推送。

**流程对比：**

```
【当前方式 - AI 主动推送】
用户消息 → RPA注入 → AI思考 → AI调用MCP → 飞书回复

【新方式 - 后台自动推送】
用户消息 → CLI执行 → JSONL产生 → SessionSync监听 → API推送 → 飞书回复
```

**优势：**
- AI 无需关心消息发送逻辑
- 统一的推送控制点
- 支持多种推送策略（实时/批量/过滤）

### 3.2 API 检查

首先验证现有 API 发送功能：

```bash
# 测试 API 发送
curl -X POST http://localhost:8000/api/v1/messages/send \
  -H "Content-Type: application/json" \
  -H "X-API-Key: claude_xxx" \
  -H "X-API-Secret: xxx" \
  -d '{
    "bot_id": "astra",
    "message_type": "card",
    "content": "{\"title\": \"测试\", \"content\": \"API 推送测试\"}",
    "chat_id": "oc_xxx"
  }'
```

**如果 API 不可用：** 需要先修复 SenderService 初始化或使用 MCP 工具作为备选。

### 3.3 Session Sync Service 实现

```python
# src/processors/claude_code/session_sync.py
"""
Claude Code 会话同步服务

职责：
1. 监听活跃会话的 JSONL 文件变化
2. 检测新的 AI 回复
3. 调用平台 API 推送到渠道

注意：这是 Claude 消费者独有功能。
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Optional, Set
from pathlib import Path

from src.core.database import get_db_session
from src.models.gateway_session import GatewaySession
from src.processors.claude_code.jsonl_parser import JSONLParser

logger = logging.getLogger(__name__)


@dataclass
class SessionSyncConfig:
    """会话同步配置"""
    poll_interval: float = 2.0  # 轮询间隔（秒）
    api_base_url: str = "http://localhost:8000"
    internal_token: str = ""  # 内部调用 Token
    max_message_length: int = 4000  # 单条消息最大长度


class SessionSyncService:
    """
    会话同步服务

    监听活跃会话的输出，自动推送到渠道。
    """

    def __init__(self, config: SessionSyncConfig = None):
        self.config = config or SessionSyncConfig()
        self._running = False
        self._session_positions: Dict[str, int] = {}  # session_id -> last_file_position
        self._processed_messages: Set[str] = set()  # 已处理消息去重

    async def start(self):
        """启动服务"""
        self._running = True
        logger.info("SessionSyncService started")

        while self._running:
            try:
                await self._poll_active_sessions()
            except Exception as e:
                logger.error(f"Poll error: {e}", exc_info=True)

            await asyncio.sleep(self.config.poll_interval)

    def stop(self):
        """停止服务"""
        self._running = False
        logger.info("SessionSyncService stopped")

    async def _poll_active_sessions(self):
        """轮询所有活跃会话"""
        active_sessions = self._get_active_sessions()

        for session in active_sessions:
            try:
                await self._check_session_output(session)
            except Exception as e:
                logger.error(f"Session {session.session_id} sync error: {e}")

    def _get_active_sessions(self) -> list:
        """获取所有活跃的 Claude 会话"""
        try:
            with get_db_session() as db:
                sessions = (
                    db.query(GatewaySession)
                    .filter(
                        GatewaySession.consumer_id == "claude_code",
                        GatewaySession.status == "active"
                    )
                    .all()
                )
                return sessions
        except Exception as e:
            logger.error(f"Failed to get active sessions: {e}")
            return []

    async def _check_session_output(self, session: GatewaySession):
        """
        检查会话新输出

        Args:
            session: GatewaySession ORM 对象
        """
        consumer_session_id = session.consumer_session_id
        if not consumer_session_id:
            return

        try:
            parser = JSONLParser(consumer_session_id)

            # 获取上次位置
            last_position = self._session_positions.get(consumer_session_id, 0)
            current_size = parser.get_file_size()

            # 文件没有变化
            if current_size <= last_position:
                return

            # 增量解析
            new_events, new_position = parser.parse_incremental(last_position)

            # 更新位置
            self._session_positions[consumer_session_id] = new_position

            # 处理新事件
            for event in new_events:
                await self._process_event(session, event)

        except FileNotFoundError:
            # JSONL 文件不存在，跳过
            logger.debug(f"JSONL not found for session {consumer_session_id}")
        except Exception as e:
            logger.error(f"Check session output error: {e}", exc_info=True)

    async def _process_event(self, session: GatewaySession, event):
        """
        处理单个事件

        只处理 AI 回复事件，推送到渠道。
        """
        if event.role != "assistant":
            return

        if not event.content:
            return

        # 去重（使用内容 hash）
        content_hash = hash(event.content[:100])
        message_key = f"{session.session_id}:{content_hash}"
        if message_key in self._processed_messages:
            return
        self._processed_messages.add(message_key)

        # 推送到渠道
        await self._push_to_channel(session, event.content)

    async def _push_to_channel(self, session: GatewaySession, content: str):
        """
        推送消息到渠道

        通过平台 MessageDispatcher 推送，支持多渠道。
        """
        # 截断过长消息
        if len(content) > self.config.max_message_length:
            content = content[:self.config.max_message_length] + "\n... (内容过长已截断)"

        try:
            # 方案 1：调用内部 API
            import httpx

            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.config.api_base_url}/api/v1/sessions/{session.session_id}/push-output",
                    headers={
                        "X-Internal-Token": self.config.internal_token,
                        "Content-Type": "application/json"
                    },
                    json={"content": content}
                )

                if response.status_code == 200:
                    logger.info(
                        f"Pushed message to session {session.session_id} "
                        f"(bot={session.bot_id}, chat={session.chat_id})"
                    )
                else:
                    logger.error(f"Push failed: {response.status_code} {response.text}")

        except Exception as e:
            logger.error(f"Push to channel error: {e}", exc_info=True)
```

### 3.4 平台 API 新增端点

```python
# src/api/v1/sessions.py
"""
会话管理 API

提供会话状态查询、输出推送等功能。
"""

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from typing import Optional
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.config import settings
from src.models.gateway_session import GatewaySession
from src.services.message_dispatcher import MessageDispatcher, DispatchRequest, DispatchSource

router = APIRouter(prefix="/sessions", tags=["sessions"])


class PushOutputRequest(BaseModel):
    """推送输出请求"""
    content: str


def verify_internal_token(x_internal_token: str = Header(...)):
    """验证内部调用 Token"""
    expected_token = getattr(settings, "INTERNAL_TOKEN", "")
    if not expected_token or x_internal_token != expected_token:
        raise HTTPException(status_code=403, detail="Invalid internal token")
    return True


@router.post("/{session_id}/push-output")
async def push_session_output(
    session_id: str,
    request: PushOutputRequest,
    db: Session = Depends(get_db),
    _: bool = Depends(verify_internal_token)
):
    """
    推送会话输出到渠道

    内部端点，由 SessionSyncService 调用。
    """
    # 获取会话
    session = db.query(GatewaySession).filter(
        GatewaySession.session_id == session_id
    ).first()

    if not session:
        return {"status": "session_not_found"}

    if session.status != "active":
        return {"status": "session_inactive"}

    # 通过 MessageDispatcher 推送
    try:
        dispatcher = MessageDispatcher(db)
        result = await dispatcher.dispatch(DispatchRequest(
            bot_id=session.bot_id,
            message_type="text",
            content=request.content,
            chat_id=session.chat_id,
            consumer_id=session.consumer_id,
            source=DispatchSource.SESSION_SYNC,
        ))

        return {
            "status": "pushed",
            "message_id": result.message_id,
            "chat_id": session.chat_id
        }

    except Exception as e:
        logger.error(f"Push output failed: {e}", exc_info=True)
        return {"status": "error", "message": str(e)}


@router.get("/{session_id}")
async def get_session(
    session_id: str,
    db: Session = Depends(get_db)
):
    """获取会话详情"""
    session = db.query(GatewaySession).filter(
        GatewaySession.session_id == session_id
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    return {
        "session_id": session.session_id,
        "bot_id": session.bot_id,
        "chat_id": session.chat_id,
        "consumer_id": session.consumer_id,
        "consumer_session_id": session.consumer_session_id,
        "status": session.status,
        "pid": session.pid,
    }


@router.get("/{session_id}/messages")
async def get_session_messages(
    session_id: str,
    limit: int = 50,
    db: Session = Depends(get_db)
):
    """
    获取会话对话历史

    解析 JSONL 文件返回对话内容。
    """
    session = db.query(GatewaySession).filter(
        GatewaySession.session_id == session_id
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if not session.consumer_session_id:
        return {"messages": [], "total": 0}

    # 使用 JSONLParser 解析
    from src.processors.claude_code.jsonl_parser import JSONLParser

    try:
        parser = JSONLParser(session.consumer_session_id)
        history = parser.get_conversation_history(limit=limit)

        return {
            "session_id": session_id,
            "messages": history,
            "total": len(history)
        }

    except FileNotFoundError:
        return {"messages": [], "total": 0, "error": "JSONL not found"}
```

### 3.5 配置项

```python
# src/core/config.py 新增

class Settings(BaseSettings):
    # ... 现有配置 ...

    # 内部调用 Token（用于 SessionSync 调用 API）
    INTERNAL_TOKEN: str = ""

    # SessionSync 配置
    SESSION_SYNC_ENABLED: bool = True
    SESSION_SYNC_POLL_INTERVAL: float = 2.0
```

```bash
# .env 新增
INTERNAL_TOKEN=your-secure-internal-token-here
SESSION_SYNC_ENABLED=true
SESSION_SYNC_POLL_INTERVAL=2.0
```

### 3.6 启动集成

修改 `start_all.sh`，添加 SessionSync 服务：

```bash
# scripts/start_all.sh 新增函数

start_session_sync() {
    log_step "启动 Session Sync Service..."

    SESSION_SYNC_LOG="$LOG_DIR/session_sync.log"
    SESSION_SYNC_PID_FILE="$DATA_DIR/session_sync.pid"

    if [ -f "$SESSION_SYNC_PID_FILE" ]; then
        log_warn "Session Sync already running"
        return 0
    fi

    nohup $ARCH_PREFIX python3 -m src.processors.claude_code.session_sync \
        > "$SESSION_SYNC_LOG" 2>&1 &

    echo $! > "$SESSION_SYNC_PID_FILE"
    log_info "Session Sync started (PID: $(cat $SESSION_SYNC_PID_FILE))"
}
```

### 3.7 验收标准

- [ ] SessionSyncService 实现完成
- [ ] `/api/v1/sessions/{session_id}/push-output` 端点可用
- [ ] 能检测到新 AI 回复并推送
- [ ] 推送到正确的 chat_id
- [ ] 去重机制生效

---

## 4. Phase 3: 前端 Gateway 展示

### 4.1 目标

新增 Web UI 渠道，用户可通过浏览器查看会话状态和对话内容。

**注意：这是新渠道，不影响现有飞书渠道。**

### 4.2 渠道架构

```
┌─────────────────────────────────────────────────────────────┐
│                        渠道层                                │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐   │
│  │   飞书群     │    │   飞书私聊   │    │   Web UI     │   │
│  │  channel=1   │    │  channel=2   │    │  channel=3   │   │
│  └──────┬───────┘    └──────┬───────┘    └──────┬───────┘   │
│         │                   │                   │           │
│         │    WebSocket      │    HTTP API       │           │
│         │                   │                   │           │
└─────────┼───────────────────┼───────────────────┼───────────┘
          │                   │                   │
          └───────────────────┼───────────────────┘
                              │
                              ▼
              ┌───────────────────────────────┐
              │     Channel Router            │
              │     (平台层统一路由)           │
              └───────────────────────────────┘
```

### 4.3 Web UI 渠道实现

```python
# src/services/channels/webapp/__init__.py
"""Web UI 渠道适配器"""

from src.services.channels.webapp.sender import WebAppSender
from src.services.channels.webapp.receiver import WebAppReceiver

__all__ = ["WebAppSender", "WebAppReceiver"]
```

```python
# src/services/channels/webapp/sender.py
"""
Web UI 发送器

通过 WebSocket 推送消息到前端。
"""

import logging
from typing import Optional
from fastapi import WebSocket

from src.services.channels.base.channel_sender import (
    ChannelSender,
    SendResult,
    SendMessage,
)

logger = logging.getLogger(__name__)


class WebAppSender(ChannelSender):
    """
    Web UI 渠道发送器

    管理 WebSocket 连接，推送消息到前端。
    """

    def __init__(self):
        # WebSocket 连接池: session_id -> WebSocket
        self._connections: dict[str, WebSocket] = {}

    def register_connection(self, session_id: str, websocket: WebSocket):
        """注册 WebSocket 连接"""
        self._connections[session_id] = websocket
        logger.info(f"WebSocket registered for session {session_id}")

    def unregister_connection(self, session_id: str):
        """注销 WebSocket 连接"""
        self._connections.pop(session_id, None)
        logger.info(f"WebSocket unregistered for session {session_id}")

    async def send(self, message: SendMessage) -> SendResult:
        """
        发送消息到 Web UI

        Args:
            message: 发送消息对象

        Returns:
            SendResult
        """
        # 查找目标 session 的 WebSocket
        websocket = self._connections.get(message.chat_id)

        if not websocket:
            logger.warning(f"No WebSocket connection for {message.chat_id}")
            return SendResult(
                success=False,
                error="No active WebSocket connection"
            )

        try:
            import json

            await websocket.send_json({
                "type": "message",
                "session_id": message.chat_id,
                "content": message.content,
                "message_type": message.message_type,
                "timestamp": message.created_at.isoformat() if message.created_at else None
            })

            return SendResult(success=True, message_id=f"ws_{message.chat_id}")

        except Exception as e:
            logger.error(f"WebSocket send error: {e}")
            return SendResult(success=False, error=str(e))

    def supports_message_type(self, message_type: str) -> bool:
        """支持的消息类型"""
        return message_type in ("text", "card")
```

```python
# src/services/channels/webapp/receiver.py
"""
Web UI 消息接收器

处理来自 Web UI 的用户输入。
"""

import logging
from typing import Optional

from src.services.channels.base.channel_receiver import (
    ChannelReceiver,
    ReceiveResult,
    ReceivedMessage,
)

logger = logging.getLogger(__name__)


class WebAppReceiver(ChannelReceiver):
    """
    Web UI 渠道接收器

    处理来自前端的用户消息。
    """

    async def receive(self, raw_message: dict) -> ReceiveResult:
        """
        处理接收到的消息

        Args:
            raw_message: 原始消息数据

        Returns:
            ReceiveResult
        """
        try:
            session_id = raw_message.get("session_id")
            content = raw_message.get("content")

            if not session_id or not content:
                return ReceiveResult(
                    success=False,
                    error="Missing session_id or content"
                )

            message = ReceivedMessage(
                message_id=f"webapp_{session_id}_{hash(content)}",
                chat_id=session_id,
                chat_type="webapp",
                content={"text": content},
                sender_id=raw_message.get("user_id", "webapp_user"),
                bot_id=raw_message.get("bot_id"),
            )

            return ReceiveResult(success=True, message=message)

        except Exception as e:
            logger.error(f"WebApp receive error: {e}")
            return ReceiveResult(success=False, error=str(e))
```

### 4.4 WebSocket 端点

```python
# src/api/v1/webapp.py
"""
Web UI API

提供 WebSocket 连接和 REST API。
"""

import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from typing import Dict

from src.services.channels.webapp.sender import WebAppSender

router = APIRouter(prefix="/webapp", tags=["webapp"])
logger = logging.getLogger(__name__)

# 全局 WebSocket 管理器
websocket_manager = WebAppSender()


@router.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    """
    WebSocket 连接端点

    前端通过此连接接收实时消息推送。
    """
    await websocket.accept()

    # 注册连接
    websocket_manager.register_connection(session_id, websocket)

    try:
        while True:
            # 接收前端消息（用户输入）
            data = await websocket.receive_json()

            # 处理用户输入（调用 Consumer 处理）
            # TODO: 调用消息处理流程

    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected: {session_id}")
    finally:
        websocket_manager.unregister_connection(session_id)


@router.get("/sessions")
async def list_sessions():
    """获取活跃会话列表"""
    from src.core.database import get_db_session
    from src.models.gateway_session import GatewaySession

    with get_db_session() as db:
        sessions = db.query(GatewaySession).filter(
            GatewaySession.status == "active"
        ).all()

        return {
            "sessions": [
                {
                    "session_id": s.session_id,
                    "bot_id": s.bot_id,
                    "chat_id": s.chat_id,
                    "consumer_id": s.consumer_id,
                    "status": s.status,
                }
                for s in sessions
            ]
        }
```

### 4.5 前端项目结构

```
src/webapp/dashboard/
├── package.json
├── tsconfig.json
├── vite.config.ts
├── src/
│   ├── main.tsx
│   ├── App.tsx
│   ├── api/
│   │   └── gateway.ts        # API 客户端
│   ├── components/
│   │   ├── SessionList.tsx   # 会话列表
│   │   ├── ChatView.tsx      # 对话视图
│   │   └── MessageInput.tsx  # 消息输入
│   ├── hooks/
│   │   └── useWebSocket.ts   # WebSocket Hook
│   └── styles/
│       └── globals.css
└── index.html
```

### 4.6 验收标准

- [ ] Web UI 渠道发送器实现
- [ ] WebSocket 端点可用
- [ ] 前端能连接并接收消息
- [ ] 会话列表展示
- [ ] 对话内容实时更新

---

## 5. Phase 4: 切换 CLI 模式

### 5.1 目标

将执行层从 RPA UI 模拟切换为 CLI 子进程调用。

**重要：这是最后一步，前面的工作都不用调整。通过配置开关控制。**

### 5.2 执行模式配置

```python
# src/core/config.py

class Settings(BaseSettings):
    # ... 现有配置 ...

    # 执行模式：rpa（默认） | cli
    EXECUTION_MODE: str = "rpa"

    # CLI 配置
    CLI_MCP_CONFIG_PATH: str = str(Path.home() / ".claude.json")
    CLI_PERMISSION_MODE: str = "bypassPermissions"
    CLI_TIMEOUT: int = 300  # 5 分钟
    CLI_OUTPUT_FORMAT: str = "text"
```

### 5.3 CLI Worker 实现

```python
# src/processors/claude_code/cli_worker.py
"""
Claude CLI Worker

通过子进程调用 Claude CLI 执行任务。
"""

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional, Tuple, List
from pathlib import Path

from src.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class CLIWorkerResult:
    """CLI 执行结果"""
    success: bool
    output: str
    error: Optional[str] = None
    exit_code: int = 0


class CLIWorker:
    """
    Claude CLI Worker

    管理 CLI 子进程调用。
    """

    def __init__(
        self,
        mcp_config_path: str = None,
        permission_mode: str = None,
        timeout: int = None,
    ):
        self.mcp_config_path = mcp_config_path or settings.CLI_MCP_CONFIG_PATH
        self.permission_mode = permission_mode or settings.CLI_PERMISSION_MODE
        self.timeout = timeout or settings.CLI_TIMEOUT

    async def execute(
        self,
        message: str,
        session_id: str,
        agent: Optional[str] = None,
        cwd: Optional[Path] = None,
    ) -> CLIWorkerResult:
        """
        执行 CLI 命令

        Args:
            message: 用户消息
            session_id: 会话 ID（用于 --resume）
            agent: 可选，指定子 agent
            cwd: 工作目录

        Returns:
            CLIWorkerResult
        """
        cmd = self._build_command(message, session_id, agent)

        logger.info(f"CLI executing: session={session_id}, agent={agent}")

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd
            )

            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=self.timeout
            )

            output = stdout.decode('utf-8') if stdout else ""
            error = stderr.decode('utf-8') if stderr else ""

            if process.returncode == 0:
                logger.info(f"CLI success: {len(output)} bytes output")
                return CLIWorkerResult(
                    success=True,
                    output=output,
                    exit_code=0
                )
            else:
                logger.error(f"CLI failed: exit_code={process.returncode}")
                return CLIWorkerResult(
                    success=False,
                    output=output,
                    error=error or output,
                    exit_code=process.returncode
                )

        except asyncio.TimeoutError:
            process.kill()
            logger.error(f"CLI timeout after {self.timeout}s")
            return CLIWorkerResult(
                success=False,
                output="",
                error=f"Execution timeout after {self.timeout} seconds",
                exit_code=-1
            )

        except Exception as e:
            logger.error(f"CLI error: {e}", exc_info=True)
            return CLIWorkerResult(
                success=False,
                output="",
                error=str(e),
                exit_code=-1
            )

    def _build_command(
        self,
        message: str,
        session_id: str,
        agent: Optional[str]
    ) -> List[str]:
        """构建 CLI 命令"""
        cmd = [
            "claude",
            "-p",  # 非交互模式
            "--mcp-config", self.mcp_config_path,
            "--permission-mode", self.permission_mode,
            "--resume", session_id,
        ]

        if agent:
            cmd.extend(["--agent", agent])

        cmd.append(message)

        return cmd
```

### 5.4 统一执行接口

```python
# src/processors/claude_code/executor.py
"""
统一执行器接口

根据配置选择 RPA 或 CLI 执行模式。
"""

from abc import ABC, abstractmethod
from typing import Tuple, Optional
from dataclasses import dataclass

from src.core.config import settings


@dataclass
class ExecutionResult:
    """执行结果"""
    success: bool
    output: str
    error: Optional[str] = None


class MessageExecutor(ABC):
    """消息执行器接口"""

    @abstractmethod
    async def execute(
        self,
        message: str,
        session_id: str,
        agent: Optional[str] = None
    ) -> ExecutionResult:
        """执行消息"""
        pass


class RPAExecutor(MessageExecutor):
    """
    RPA 执行器

    现有 AppleScript UI 模拟方式。
    """

    async def execute(
        self,
        message: str,
        session_id: str,
        agent: Optional[str] = None
    ) -> ExecutionResult:
        """
        使用 RPA 方式执行

        调用现有的 activate_and_paste 逻辑。
        """
        from src.processors.claude_code.locator import activate_and_paste
        from src.processors.claude_code.session_capture import ClaudeSessionCapture

        # 获取窗口信息（使用 session_id 查找）
        capture = ClaudeSessionCapture()
        # ... 现有 RPA 逻辑 ...

        # 简化：直接返回成功，实际需要完整实现
        return ExecutionResult(success=True, output="")


class CLIExecutor(MessageExecutor):
    """
    CLI 执行器

    新的 CLI 子进程方式。
    """

    def __init__(self):
        from src.processors.claude_code.cli_worker import CLIWorker
        self.worker = CLIWorker()

    async def execute(
        self,
        message: str,
        session_id: str,
        agent: Optional[str] = None
    ) -> ExecutionResult:
        """使用 CLI 方式执行"""
        result = await self.worker.execute(message, session_id, agent)
        return ExecutionResult(
            success=result.success,
            output=result.output,
            error=result.error
        )


def get_executor() -> MessageExecutor:
    """
    根据配置获取执行器

    Returns:
        MessageExecutor 实例
    """
    if settings.EXECUTION_MODE == "cli":
        return CLIExecutor()
    else:
        return RPAExecutor()
```

### 5.5 集成到现有流程

修改 `BaseRPABridge._inject_with_retry`，使用统一执行接口：

```python
# src/processors/base_rpa.py

# 在 _inject_with_retry 方法中

def _inject_with_retry(self, text: str, ...):
    """带重试的注入"""

    # 使用统一执行接口
    from src.processors.claude_code.executor import get_executor

    executor = get_executor()

    # 异步执行需要特殊处理（因为现有代码是同步的）
    import asyncio

    # 获取或创建事件循环
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    result = loop.run_until_complete(
        executor.execute(text, session.consumer_session_id)
    )

    if result.success:
        return True, result.output
    else:
        return False, result.error or "Execution failed"
```

### 5.6 环境变量配置

```bash
# .env

# 执行模式切换
EXECUTION_MODE=rpa  # 或 cli

# CLI 配置
CLI_MCP_CONFIG_PATH=~/.claude.json
CLI_PERMISSION_MODE=bypassPermissions
CLI_TIMEOUT=300
```

### 5.7 验收标准

- [ ] CLIWorker 实现完成
- [ ] MessageExecutor 接口定义
- [ ] 配置开关生效
- [ ] `EXECUTION_MODE=cli` 时使用 CLI 执行
- [ ] `EXECUTION_MODE=rpa` 时使用原有 RPA
- [ ] 会话恢复正常
- [ ] 回复自动推送到渠道

---

## 6. 数据流完整图示

### 6.1 切换前（RPA 模式）

```
飞书消息 ────────────────────────────────────────────────────────────┐
                                                                      │
     ┌────────────────────────────────────────────────────────────────┘
     │
     ▼
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│  WebSocket      │────▶│  PostgreSQL     │────▶│  RPA Bridge     │
│  Receiver       │     │  (消息队列)      │     │  (拉取消息)      │
└─────────────────┘     └─────────────────┘     └────────┬────────┘
                                                         │
                                                         ▼
                         ┌───────────────────────────────────────────┐
                         │              终端窗口                      │
                         │  ┌─────────────────────────────────────┐  │
                         │  │  AppleScript activate               │  │
                         │  │  AppleScript Cmd+V paste            │  │
                         │  │  AppleScript Enter                  │  │
                         │  └─────────────────────────────────────┘  │
                         └───────────────────────────────────────────┘
                                                         │
                                                         ▼
                         ┌───────────────────────────────────────────┐
                         │              Claude 进程                  │
                         │  处理消息 → AI 回复                       │
                         │  调用 mcp__astra-gateway__send_message    │
                         └───────────────────────────────────────────┘
                                                         │
                                                         ▼
                                              ┌─────────────────┐
                                              │  飞书 API       │
                                              │  发送回复       │
                                              └─────────────────┘
```

### 6.2 切换后（CLI 模式）

```
飞书消息 ────────────────────────────────────────────────────────────┐
                                                                      │
     ┌────────────────────────────────────────────────────────────────┘
     │
     ▼
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│  WebSocket      │────▶│  PostgreSQL     │────▶│  CLI Worker     │
│  Receiver       │     │  (消息队列)      │     │  (拉取消息)      │
└─────────────────┘     └─────────────────┘     └────────┬────────┘
                                                         │
                                                         ▼
                         ┌───────────────────────────────────────────┐
                         │              后台子进程                    │
                         │  claude -p --resume $SESSION_ID "$MSG"     │
                         │  --mcp-config ~/.claude.json              │
                         │  --permission-mode bypassPermissions      │
                         └───────────────────────────────────────────┘
                                                         │
                         ┌───────────────┬───────────────┘
                         │               │
                         ▼               ▼
              ┌─────────────────┐   ┌─────────────────┐
              │  JSONL 文件     │   │  stdout 输出    │
              │  ~/.claude/     │   │  (可选)         │
              └────────┬────────┘   └─────────────────┘
                       │
                       ▼
              ┌─────────────────┐
              │  JSONL Parser   │
              │  解析 AI 回复    │
              └────────┬────────┘
                       │
                       ▼
              ┌─────────────────┐
              │  SessionSync    │
              │  检测新输出      │
              └────────┬────────┘
                       │
                       ▼
              ┌─────────────────┐     ┌─────────────────┐
              │  MessageDispatch│────▶│  飞书 API       │
              │  (平台层)        │     │  发送回复       │
              └─────────────────┘     └─────────────────┘
```

---

## 7. 实施时间线

| 阶段 | 任务 | 预计时间 | 依赖 | 可并行 |
|------|------|----------|------|--------|
| **Phase 1** | JSONL Parser | 2 天 | 无 | - |
| **Phase 2** | SessionSync + API | 3 天 | Phase 1 | - |
| **Phase 3** | Web UI 渠道 | 5 天 | Phase 1 | 可与 Phase 2 并行 |
| **Phase 4** | CLI 切换 | 2 天 | Phase 1, 2 | - |
| **总计** | | **12 天** | | |

---

## 8. 风险与缓解

| 风险 | 概率 | 影响 | 缓解措施 |
|------|------|------|----------|
| JSONL 格式变更 | 中 | 高 | 版本锁定 + 容错解析 + 变更检测 |
| CLI 冷启动延迟 | 低 | 低 | 已验证可接受（<15s） |
| MCP 配置未加载 | 低 | 中 | 显式 `--mcp-config` 参数 |
| API 推送失败 | 中 | 中 | MCP 工具备选 + 重试机制 |
| WebSocket 断连 | 中 | 低 | 自动重连 + 心跳检测 |

---

## 9. 回滚方案

### 9.1 Phase 1-3 回滚

这些阶段不修改现有流程，直接禁用新功能即可：

```bash
# 禁用 SessionSync
SESSION_SYNC_ENABLED=false

# 不启动 Web UI 渠道
```

### 9.2 Phase 4 回滚

切换配置即可回滚：

```bash
# 切换回 RPA 模式
EXECUTION_MODE=rpa
```

重启服务生效，无需代码修改。

---

## 附录：文件清单

### 新增文件

| 文件路径 | 说明 |
|---------|------|
| `src/processors/claude_code/jsonl_parser.py` | JSONL 解析器 |
| `src/processors/claude_code/session_sync.py` | 会话同步服务 |
| `src/processors/claude_code/cli_worker.py` | CLI Worker |
| `src/processors/claude_code/executor.py` | 统一执行器接口 |
| `src/services/channels/webapp/__init__.py` | Web UI 渠道包 |
| `src/services/channels/webapp/sender.py` | Web UI 发送器 |
| `src/services/channels/webapp/receiver.py` | Web UI 接收器 |
| `src/api/v1/sessions.py` | 会话 API |
| `src/api/v1/webapp.py` | Web UI API |
| `src/webapp/dashboard/` | 前端项目目录 |

### 修改文件

| 文件路径 | 修改内容 |
|---------|---------|
| `src/core/config.py` | 新增配置项 |
| `src/processors/base_rpa.py` | 集成统一执行器 |
| `scripts/start_all.sh` | 添加 SessionSync 启动 |
| `.env.example` | 新增环境变量模板 |