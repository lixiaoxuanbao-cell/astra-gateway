"""
Consumer Management Tools for MCP Server
Handles consumer registration, info retrieval, and access validation
"""

import logging
from typing import Any, Dict

from src.core.registry import ConsumerRegistry

logger = logging.getLogger(__name__)


class ConsumerToolHandler:
    """
    Handler for consumer-related MCP tools
    """

    def __init__(self, registry: ConsumerRegistry):
        self.registry = registry

    async def register_consumer(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        Register a new consumer to the gateway

        Args:
            args: Dictionary containing consumer registration parameters
                - name (str): Unique consumer name
                - type (str): Consumer type
                - owner_name (str): Owner's name
                - owner_email (str): Owner's email
                - description (str, optional): Consumer description
                - webhook_url (str, optional): Webhook URL for callbacks
                - allowed_bots (list, optional): List of accessible bot IDs
                - permissions (list, optional): List of granted permissions
                - rate_limit (int, optional): Rate limit per minute

        Returns:
            Dictionary with registration result including API credentials

        Raises:
            ValueError: If validation fails or consumer already exists
        """
        try:
            consumer = self.registry.register_consumer(
                name=args["name"],
                consumer_type=args["type"],
                owner_name=args["owner_name"],
                owner_email=args["owner_email"],
                description=args.get("description"),
                webhook_url=args.get("webhook_url"),
                permissions=args.get("permissions"),
                rate_limit=args.get("rate_limit"),
                created_by="mcp_server",
            )

            logger.info(f"Consumer registered via MCP: {consumer.consumer_id}")

            return {
                "success": True,
                "consumer_id": consumer.consumer_id,
                "api_key": consumer.api_key,
                "api_secret": consumer.api_secret,
                "status": "registered",
                "message": f"Consumer '{args['name']}' registered successfully. "
                f"Please save your API credentials securely.",
            }

        except ValueError as e:
            logger.warning(f"Consumer registration validation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to register consumer: {e}", exc_info=True)
            raise RuntimeError(f"Registration failed: {str(e)}")

    async def get_consumer_info(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        Retrieve consumer information using API credentials

        Args:
            args: Dictionary containing authentication parameters
                - api_key (str): Consumer API key
                - api_secret (str): Consumer API secret

        Returns:
            Dictionary with consumer information (excluding sensitive data)

        Raises:
            ValueError: If authentication fails
        """
        try:
            consumer = self.registry.authenticate_consumer(
                args["api_key"], args["api_secret"]
            )

            if not consumer:
                raise ValueError("Invalid API credentials")

            info = consumer.to_dict()
            # Remove sensitive information
            info.pop("api_secret", None)

            logger.info(f"Consumer info retrieved via MCP: {consumer.consumer_id}")

            return {"success": True, "consumer": info}

        except ValueError:
            raise
        except Exception as e:
            logger.error(f"Failed to get consumer info: {e}", exc_info=True)
            raise RuntimeError(f"Failed to retrieve consumer info: {str(e)}")

    async def validate_access(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        Validate if a consumer has access to a specific bot and permission

        Args:
            args: Dictionary containing validation parameters
                - api_key (str): Consumer API key
                - api_secret (str): Consumer API secret
                - bot_id (str): Bot ID to check access for
                - permission (str, optional): Specific permission to check

        Returns:
            Dictionary with validation result and consumer access details

        Raises:
            ValueError: If authentication fails
        """
        try:
            consumer = self.registry.authenticate_consumer(
                args["api_key"], args["api_secret"]
            )

            if not consumer:
                raise ValueError("Invalid API credentials")

            can_access = self.registry.validate_consumer_access(
                consumer, args["bot_id"], args.get("permission")
            )

            logger.info(
                f"Access validation via MCP: consumer={consumer.consumer_id}, "
                f"bot={args['bot_id']}, can_access={can_access}"
            )

            return {
                "success": True,
                "can_access": can_access,
                "consumer_id": consumer.consumer_id,
                "consumer_name": consumer.name,
                "bot_id": args["bot_id"],
                "permission": args.get("permission"),
                "permissions": consumer.permissions,
                "status": consumer.status,
            }

        except ValueError:
            raise
        except Exception as e:
            logger.error(f"Failed to validate access: {e}", exc_info=True)
            raise RuntimeError(f"Access validation failed: {str(e)}")


# Tool instance factory functions for easy import


def register_consumer_tool(registry: ConsumerRegistry) -> ConsumerToolHandler:
    """Create a consumer tool handler for registration"""
    return ConsumerToolHandler(registry)


def get_consumer_info_tool(registry: ConsumerRegistry) -> ConsumerToolHandler:
    """Create a consumer tool handler for info retrieval"""
    return ConsumerToolHandler(registry)


def validate_access_tool(registry: ConsumerRegistry) -> ConsumerToolHandler:
    """Create a consumer tool handler for access validation"""
    return ConsumerToolHandler(registry)
