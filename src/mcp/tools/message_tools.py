"""
Message Operation Tools for MCP Server
Handles message sending and related operations
"""

import logging
from typing import Any, Dict

from src.core.registry import ConsumerRegistry

logger = logging.getLogger(__name__)


class MessageToolHandler:
    """
    Handler for message-related MCP tools

    注意：send_message 功能已迁移至 MessageDispatcher 统一分发器，
    此处仅保留 get_message_history 等查询类方法。
    """

    def __init__(self, registry: ConsumerRegistry):
        self.registry = registry

    async def get_message_history(
        self, consumer_id: str, limit: int = 50, bot_id: str = None, status: str = None
    ) -> Dict[str, Any]:
        """
        Retrieve message history for a consumer

        Args:
            consumer_id: Consumer ID to get history for
            limit: Maximum number of messages to return (default: 50)
            bot_id: Optional filter for specific bot
            status: Optional filter for specific message status

        Returns:
            Dictionary with message history
        """
        try:
            pass

            from src.models.sent_message import SentMessage

            query = self.registry.db.query(SentMessage).filter(
                SentMessage.consumer_id == consumer_id
            )

            if bot_id:
                query = query.filter(SentMessage.bot_id == bot_id)
            if status:
                query = query.filter(SentMessage.status == status)

            messages = query.order_by(SentMessage.created_at.desc()).limit(limit).all()

            logger.info(
                f"Message history retrieved via MCP: consumer={consumer_id}, "
                f"count={len(messages)}"
            )

            return {
                "success": True,
                "messages": [msg.to_dict() for msg in messages],
                "total": len(messages),
                "limit": limit,
            }

        except Exception as e:
            logger.error(f"Failed to get message history: {e}", exc_info=True)
            raise RuntimeError(f"Failed to retrieve message history: {str(e)}")


def send_message_tool(registry: ConsumerRegistry) -> MessageToolHandler:
    """Create a message tool handler for sending messages"""
    return MessageToolHandler(registry)


def message_history_tool(registry: ConsumerRegistry) -> MessageToolHandler:
    """Create a message tool handler for retrieving history"""
    return MessageToolHandler(registry)
