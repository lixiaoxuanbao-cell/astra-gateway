"""
Unit tests for RelayService and relay MCP tools
"""

import pytest

from src.mcp.tools import relay_tools
from src.services.relay_service import RelayService


@pytest.mark.asyncio
async def test_relay_service_push_listen_ack(db_session):
    service = RelayService(db_session)
    consumer_id = "test_relay_consumer"

    # 1. Push event
    push_res = service.push_event(
        consumer_id=consumer_id,
        event_type="test_alert",
        content={"symbol": "sh.600882", "alert": "breakout"},
    )
    assert push_res["success"] is True
    msg_id = push_res["message_id"]

    # 2. Listen events
    listen_res = await service.listen_events(
        consumer_id=consumer_id,
        timeout_seconds=2,
    )
    assert listen_res["success"] is True
    assert listen_res["has_events"] is True
    assert any(e["message_id"] == msg_id for e in listen_res["events"])

    # 3. Ack messages
    ack_res = service.ack_messages([msg_id])
    assert ack_res["success"] is True
    assert ack_res["acked_count"] >= 1

    # 4. Listen on empty queue (timeout)
    empty_res = await service.listen_events(
        consumer_id=consumer_id,
        timeout_seconds=1,
        poll_interval=0.2,
    )
    assert empty_res["success"] is True
    assert empty_res["has_events"] is False
    assert empty_res["count"] == 0


@pytest.mark.asyncio
async def test_relay_mcp_tools(db_session):
    consumer_id = "test_mcp_consumer"

    # Test push tool
    push_res = await relay_tools.relay_push_event(
        db_session,
        {
            "consumer_id": consumer_id,
            "event_type": "quote_alert",
            "content": {"price": 20.25},
        },
    )
    assert push_res["success"] is True
    msg_id = push_res["message_id"]

    # Test listen tool
    listen_res = await relay_tools.relay_listen(
        db_session,
        {"consumer_id": consumer_id, "timeout_seconds": 2},
    )
    assert listen_res["success"] is True
    assert listen_res["has_events"] is True

    # Test ack tool
    ack_res = await relay_tools.relay_ack(db_session, {"message_ids": [msg_id]})
    assert ack_res["success"] is True
    assert ack_res["acked_count"] >= 1
