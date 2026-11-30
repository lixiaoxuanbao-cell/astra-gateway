"""
MCP Tools for Relay Event Bus
Allows agents to listen on long-polling event queue, push custom events, and acknowledge messages.
"""

from __future__ import annotations

from typing import Any, Dict

from sqlalchemy.orm import Session

from src.services.relay_service import RelayService

TOOL_NAMES = ["relay_listen", "relay_push_event", "relay_ack"]


async def relay_listen(db_session: Session, args: Dict[str, Any]) -> Dict[str, Any]:
    """
    MCP tool: relay_listen
    Long-polls for incoming events/messages.
    """
    consumer_id = args.get("consumer_id", "antigravity")
    timeout_seconds = int(args.get("timeout_seconds", 30))
    ack_message_ids = args.get("ack_message_ids", [])

    service = RelayService(db_session)
    return await service.listen_events(
        consumer_id=consumer_id,
        timeout_seconds=timeout_seconds,
        ack_message_ids=ack_message_ids,
    )


async def relay_push_event(db_session: Session, args: Dict[str, Any]) -> Dict[str, Any]:
    """
    MCP tool: relay_push_event
    Injects a custom event into the relay queue.
    """
    consumer_id = args.get("consumer_id", "antigravity")
    event_type = args.get("event_type", "custom_event")
    content = args.get("content", {})
    bot_id = args.get("bot_id", "ops")
    sender_id = args.get("sender_id", "system")
    chat_id = args.get("chat_id")

    service = RelayService(db_session)
    return service.push_event(
        consumer_id=consumer_id,
        event_type=event_type,
        content=content,
        bot_id=bot_id,
        sender_id=sender_id,
        chat_id=chat_id,
    )


async def relay_ack(db_session: Session, args: Dict[str, Any]) -> Dict[str, Any]:
    """
    MCP tool: relay_ack
    Acknowledges processed messages.
    """
    message_ids = args.get("message_ids", [])
    service = RelayService(db_session)
    return service.ack_messages(message_ids)
