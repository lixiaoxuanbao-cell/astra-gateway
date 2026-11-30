"""
Relay Service for Astra Gateway
Provides long-polling event listener, self-event injection, and message ACK.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from src.core.logging_config import get_logger
from src.models.consumer import Consumer, _hash_secret
from src.models.received_message import ReceivedMessage

logger = get_logger(__name__)


class RelayService:
    """Relay Service supporting long-polling event retrieval and event injection."""

    def __init__(self, db_session: Session):
        self.db = db_session

    def _ensure_consumer(self, consumer_id: str) -> str:
        """Ensure consumer exists in DB to satisfy foreign key constraint."""
        c = self.db.query(Consumer).filter(Consumer.consumer_id == consumer_id).first()
        if not c:
            dummy_key = f"fg_{uuid.uuid4().hex}"
            dummy_secret = _hash_secret(uuid.uuid4().hex)
            c = Consumer(
                consumer_id=consumer_id,
                name=consumer_id,
                type="agent",
                status="active",
                api_key=dummy_key,
                api_secret=dummy_secret,
            )
            self.db.add(c)
            self.db.flush()
        return consumer_id

    async def listen_events(
        self,
        consumer_id: str = "antigravity",
        timeout_seconds: int = 30,
        ack_message_ids: Optional[List[str]] = None,
        poll_interval: float = 0.5,
    ) -> Dict[str, Any]:
        """
        Long-polling method to listen for incoming messages/events.
        Blocks until a pending message is found or timeout is reached.
        """
        # 1. First, process any pending ACKs
        if ack_message_ids:
            self.ack_messages(ack_message_ids)

        timeout_seconds = max(1, min(timeout_seconds, 300))
        start_time = asyncio.get_event_loop().time()

        while True:
            try:
                # Refresh session state to see newly committed rows from other connections
                self.db.expire_all()

                # Query pending messages for this consumer
                messages = (
                    self.db.query(ReceivedMessage)
                    .filter(
                        ReceivedMessage.consumer_id == consumer_id,
                        ReceivedMessage.status == "pending",
                    )
                    .order_by(ReceivedMessage.created_at.asc())
                    .limit(10)
                    .all()
                )

                if messages:
                    msg_list = []
                    for m in messages:
                        # Mark as sent/delivering
                        m.status = "sent"
                        m.delivered_at = datetime.utcnow()
                        msg_list.append(m.to_dict())

                    self.db.commit()
                    logger.info(
                        f"RelayService dispatched {len(msg_list)} event(s) to {consumer_id}"
                    )
                    return {
                        "success": True,
                        "has_events": True,
                        "events": msg_list,
                        "count": len(msg_list),
                    }

            except Exception as e:
                self.db.rollback()
                logger.error(f"Error checking relay events: {e}", exc_info=True)

            # Check timeout
            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed >= timeout_seconds:
                break

            await asyncio.sleep(poll_interval)

        return {
            "success": True,
            "has_events": False,
            "events": [],
            "count": 0,
            "message": f"Timeout after {timeout_seconds}s with no new events.",
        }

    def push_event(
        self,
        consumer_id: str = "antigravity",
        event_type: str = "custom_event",
        content: Any = None,
        bot_id: str = "ops",
        sender_id: str = "system",
        chat_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Inject a new event/message directly into the relay queue.
        """
        try:
            self._ensure_consumer(consumer_id)
            msg_id = f"relay_evt_{uuid.uuid4().hex[:16]}"
            json_content = (
                content if isinstance(content, (dict, list)) else {"text": str(content)}
            )
            if isinstance(json_content, dict) and "event_type" not in json_content:
                json_content["event_type"] = event_type

            record = ReceivedMessage(
                message_id=msg_id,
                consumer_id=consumer_id,
                bot_id=bot_id,
                message_type="card" if isinstance(content, dict) else "text",
                content=json_content,
                raw_content=str(content),
                sender_id=sender_id,
                chat_id=chat_id or os.environ.get("DEFAULT_CHAT_ID", ""),
                status="pending",
                created_at=datetime.utcnow(),
            )
            self.db.add(record)
            self.db.commit()
            logger.info(
                f"Relay event injected: {msg_id} ({event_type}) -> {consumer_id}"
            )

            return {
                "success": True,
                "message_id": msg_id,
                "event_type": event_type,
                "status": "pending",
            }
        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to push relay event: {e}", exc_info=True)
            return {"success": False, "error": str(e)}

    def ack_messages(self, message_ids: List[str]) -> Dict[str, Any]:
        """
        Acknowledge messages by marking their status as completed.
        """
        if not message_ids:
            return {"success": True, "acked_count": 0}

        try:
            count = (
                self.db.query(ReceivedMessage)
                .filter(ReceivedMessage.message_id.in_(message_ids))
                .update(
                    {"status": "completed", "delivered_at": datetime.utcnow()},
                    synchronize_session=False,
                )
            )
            self.db.commit()
            logger.info(f"RelayService acknowledged {count} message(s)")
            return {"success": True, "acked_count": count}
        except Exception as e:
            self.db.rollback()
            logger.error(f"Failed to ack relay messages: {e}", exc_info=True)
            return {"success": False, "error": str(e)}
