"""MCP 幂等极性回归测试。

2026-08-26 事故：mcp_server.py bitable 写工具分支曾把 _check_idempotency
的返回值用 not 反转（commit 2a69ef1 引入），导致：
① 首调必拒"重复请求"、重发才执行；② 真重复反而放行（双写风险）。
本文件锁定正确极性：True=重复（拦截），False=首次（放行）。
"""

import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.core.database import Base
from src.mcp.mcp_server import MCPContext, MCPServer, _check_idempotency
from src.models.mcp_idempotency import MCPIdempotency


@pytest.fixture
def db_session():
    """内存 SQLite，仅建幂等表（全量建表会因 JSONB 不兼容 SQLite 失败）"""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[MCPIdempotency.__table__])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def server(db_session):
    ctx = MCPContext(
        db_session=db_session,
        registry=Mock(),
        security=Mock(),
    )
    return MCPServer(ctx=ctx)


def _req(name: str, args: dict) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }


def _result_text(resp: dict) -> dict:
    return json.loads(resp["result"]["content"][0]["text"])


# ── _check_idempotency 语义 ────────────────────────────────


@pytest.mark.unit
def test_check_first_call_returns_false(db_session):
    """首次调用：False（放行），并落一条幂等记录"""
    args = {"api_key": "k", "app_token": "x", "table_id": "t", "fields": {"a": 1}}
    assert _check_idempotency("bitable_create_record", args, db_session) is False
    assert db_session.query(MCPIdempotency).count() == 1


@pytest.mark.unit
def test_check_same_args_returns_true(db_session):
    """同参数二次调用：True（重复，拦截）——api_key/secret 不参与 hash"""
    args = {"api_key": "k", "api_secret": "s", "fields": {"a": 1}}
    assert _check_idempotency("bitable_create_record", args, db_session) is False
    assert _check_idempotency("bitable_create_record", args, db_session) is True


@pytest.mark.unit
def test_check_different_args_allowed(db_session):
    """参数不同（即使同工具）：各自放行"""
    a1 = {"fields": {"a": 1}}
    a2 = {"fields": {"a": 2}}
    assert _check_idempotency("bitable_create_record", a1, db_session) is False
    assert _check_idempotency("bitable_create_record", a2, db_session) is False


@pytest.mark.unit
def test_check_expired_record_purged(db_session):
    """过期记录被清理：窗口外同参数重新放行"""
    args = {"fields": {"a": 1}}
    assert _check_idempotency("bitable_create_record", args, db_session) is False
    db_session.query(MCPIdempotency).update(
        {"expires_at": datetime.utcnow() - timedelta(seconds=1)}
    )
    db_session.commit()
    assert _check_idempotency("bitable_create_record", args, db_session) is False


# ── 分发极性（2026-08-26 反转事故的直接回归）───────────────


@pytest.mark.asyncio
async def test_write_tool_first_call_executes(server, monkeypatch):
    """首调必须执行工具本体，不得误拒"重复请求"（旧 bug：首调必拒）"""
    tool = AsyncMock(return_value={"success": True, "record_id": "rec1"})
    monkeypatch.setattr(
        "src.mcp.tools.bitable_tools.bitable_create_record", tool, raising=False
    )
    resp = await server._handle_call_tool(
        _req("bitable_create_record", {"app_token": "x", "fields": {"a": 1}})
    )
    assert tool.await_count == 1, "首调必须真正执行写工具"
    assert _result_text(resp)["success"] is True


@pytest.mark.asyncio
async def test_write_tool_duplicate_blocked(server, monkeypatch):
    """同参数重发必须拦截、不得二次执行（旧 bug：真重复放行 → 双写）"""
    tool = AsyncMock(return_value={"success": True, "record_id": "rec1"})
    monkeypatch.setattr(
        "src.mcp.tools.bitable_tools.bitable_update_record", tool, raising=False
    )
    args = {"app_token": "x", "record_id": "r1", "fields": {"a": 1}}
    await server._handle_call_tool(_req("bitable_update_record", args))
    resp2 = await server._handle_call_tool(_req("bitable_update_record", args))
    assert tool.await_count == 1, "重复请求不得再次执行工具"
    body = _result_text(resp2)
    assert body["success"] is False
    assert "重复请求" in body["error"]


@pytest.mark.asyncio
async def test_write_tool_different_args_both_execute(server, monkeypatch):
    """不同参数的两次写调用都应执行"""
    tool = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(
        "src.mcp.tools.bitable_tools.bitable_delete_record", tool, raising=False
    )
    await server._handle_call_tool(_req("bitable_delete_record", {"record_id": "r1"}))
    await server._handle_call_tool(_req("bitable_delete_record", {"record_id": "r2"}))
    assert tool.await_count == 2
