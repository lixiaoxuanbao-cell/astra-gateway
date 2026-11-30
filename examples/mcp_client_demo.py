#!/usr/bin/env python3
"""
Astra Gateway MCP Client Demo

This example demonstrates how to use the MCP (Model Context Protocol)
tools provided by Astra Gateway from a Python client.

Usage:
    python mcp_client_demo.py

Environment Variables:
    FEISHU_GATEWAY_API_KEY: Your API key
    FEISHU_GATEWAY_API_SECRET: Your API secret
    FEISHU_GATEWAY_BASE_URL: Gateway base URL (default: http://localhost:8000)
"""

import os
import sys
import json
import asyncio
import logging
from typing import Dict, Any, Optional
from datetime import datetime

# Add parent directory to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class MCPClientError(Exception):
    """Custom exception for MCP client errors"""
    pass


class MCPClient:
    """
    Astra Gateway MCP Client

    Provides a Python interface for interacting with MCP tools
    exposed by the Astra Gateway service.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        api_secret: str,
        timeout: int = 30
    ):
        """
        Initialize the MCP client

        Args:
            base_url: Base URL of the Astra Gateway
            api_key: API key for authentication
            api_secret: API secret for authentication
            timeout: Request timeout in seconds
        """
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout

        # Import HTTP client
        try:
            import httpx
            self.http_client = httpx
        except ImportError:
            import requests
            self.http_client = requests

        logger.info(f"MCP Client initialized for {base_url}")

    def _make_request(
        self,
        tool_name: str,
        parameters: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Make an MCP tool request to the gateway

        Args:
            tool_name: Name of the MCP tool to execute
            parameters: Parameters for the tool

        Returns:
            Response from the MCP tool execution
        """
        # Add authentication to parameters
        params = {
            **parameters,
            "api_key": self.api_key,
            "api_secret": self.api_secret
        }

        # Construct request
        url = f"{self.base_url}/api/v1/mcp/{tool_name}"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json"
        }

        try:
            if self.http_client.__name__ == "httpx":
                # Use httpx for async support
                with self.http_client.Client() as client:
                    response = client.post(
                        url,
                        json=params,
                        headers=headers,
                        timeout=self.timeout
                    )
                    response.raise_for_status()
                    return response.json()
            else:
                # Use requests for synchronous requests
                response = self.http_client.post(
                    url,
                    json=params,
                    headers=headers,
                    timeout=self.timeout
                )
                response.raise_for_status()
                return response.json()

        except self.http_client.HTTPError as e:
            logger.error(f"HTTP error: {e}")
            raise MCPClientError(f"Request failed: {e}")
        except Exception as e:
            logger.error(f"Request error: {e}")
            raise MCPClientError(f"Request error: {e}")

    def execute_tool(
        self,
        tool_name: str,
        parameters: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Execute an MCP tool

        Args:
            tool_name: Name of the tool to execute
            parameters: Tool parameters (optional)

        Returns:
            Tool execution result

        Raises:
            MCPClientError: If tool execution fails
        """
        parameters = parameters or {}

        logger.info(f"Executing tool: {tool_name}")

        try:
            result = self._make_request(tool_name, parameters)

            if not result.get("success"):
                error = result.get("error", "Unknown error")
                raise MCPClientError(f"Tool execution failed: {error}")

            return result.get("result", result)

        except MCPClientError:
            raise
        except Exception as e:
            logger.error(f"Tool execution error: {e}")
            raise MCPClientError(f"Tool execution error: {e}")

    # Convenience methods for common tools

    def register_consumer(
        self,
        name: str,
        consumer_type: str,
        owner_name: str,
        owner_email: str,
        **kwargs
    ) -> Dict[str, Any]:
        """
        Register a new consumer

        Args:
            name: Consumer name
            consumer_type: Type of consumer
            owner_name: Owner's name
            owner_email: Owner's email
            **kwargs: Additional optional parameters

        Returns:
            Registration result with consumer_id and credentials
        """
        params = {
            "name": name,
            "type": consumer_type,
            "owner_name": owner_name,
            "owner_email": owner_email,
            **kwargs
        }
        return self.execute_tool("register_consumer", params)

    def send_message(
        self,
        bot_id: str,
        message_type: str,
        content: Dict[str, Any],
        chat_id: Optional[str] = None,
        thread_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Send a message through the gateway

        Args:
            bot_id: Target bot ID
            message_type: Message type (text, card, file)
            content: Message content
            chat_id: Optional chat ID
            thread_id: Optional thread ID

        Returns:
            Message send result with message_id
        """
        params = {
            "bot_id": bot_id,
            "message_type": message_type,
            "content": content
        }
        if chat_id:
            params["chat_id"] = chat_id
        if thread_id:
            params["thread_id"] = thread_id

        return self.execute_tool("send_message", params)

    def get_consumer_info(self) -> Dict[str, Any]:
        """
        Get current consumer information

        Returns:
            Consumer information
        """
        return self.execute_tool("get_consumer_info", {})

    def get_message_history(
        self,
        limit: int = 50,
        bot_id: Optional[str] = None,
        status: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get message history

        Args:
            limit: Maximum number of messages to return
            bot_id: Optional bot ID filter
            status: Optional status filter

        Returns:
            Message history
        """
        params = {"limit": limit}
        if bot_id:
            params["bot_id"] = bot_id
        if status:
            params["status"] = status

        return self.execute_tool("get_message_history", params)

    def validate_access(
        self,
        bot_id: str,
        permission: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Validate access to a bot

        Args:
            bot_id: Bot ID to validate
            permission: Optional specific permission

        Returns:
            Access validation result
        """
        params = {"bot_id": bot_id}
        if permission:
            params["permission"] = permission

        return self.execute_tool("validate_access", params)

    def rotate_api_keys(self) -> Dict[str, Any]:
        """
        Rotate API keys

        Returns:
            New API credentials
        """
        return self.execute_tool("rotate_api_keys", {})


async def demo_workflow():
    """
    Demonstrate a typical workflow using the MCP client
    """
    # Get configuration from environment
    base_url = os.getenv(
        "FEISHU_GATEWAY_BASE_URL",
        "http://localhost:8000"
    )
    api_key = os.getenv("FEISHU_GATEWAY_API_KEY", "")
    api_secret = os.getenv("FEISHU_GATEWAY_API_SECRET", "")

    if not api_key or not api_secret:
        logger.error(
            "Please set FEISHU_GATEWAY_API_KEY and "
            "FEISHU_GATEWAY_API_SECRET environment variables"
        )
        return

    # Initialize client
    client = MCPClient(
        base_url=base_url,
        api_key=api_key,
        api_secret=api_secret
    )

    print("\n" + "=" * 60)
    print("Astra Gateway MCP Client Demo")
    print("=" * 60 + "\n")

    # Example 1: Get consumer info
    print("1. Getting consumer information...")
    try:
        info = client.get_consumer_info()
        print(f"   Consumer: {info.get('name', 'Unknown')}")
        print(f"   Type: {info.get('type', 'Unknown')}")
        print(f"   Status: {info.get('status', 'Unknown')}")
    except MCPClientError as e:
        print(f"   Error: {e}")

    # Example 2: Validate access
    print("\n2. Validating access to 'ops' bot...")
    try:
        access = client.validate_access("ops")
        can_access = access.get("can_access", False)
        print(f"   Access: {'Granted' if can_access else 'Denied'}")
    except MCPClientError as e:
        print(f"   Error: {e}")

    # Example 3: Send a text message
    print("\n3. Sending a text message...")
    try:
        result = client.send_message(
            bot_id="ops",
            message_type="text",
            content={
                "text": f"MCP Demo: Hello from Python client at {datetime.now()}"
            }
        )
        print(f"   Message sent: {result.get('message_id', 'Unknown')}")
        print(f"   Status: {result.get('status', 'Unknown')}")
    except MCPClientError as e:
        print(f"   Error: {e}")

    # Example 4: Get message history
    print("\n4. Getting recent message history...")
    try:
        history = client.get_message_history(limit=5)
        total = history.get("total", 0)
        messages = history.get("messages", [])
        print(f"   Total messages: {total}")
        print(f"   Recent messages: {len(messages)}")
        for msg in messages[:3]:
            print(f"   - {msg.get('message_id', 'Unknown')}: "
                  f"{msg.get('status', 'Unknown')}")
    except MCPClientError as e:
        print(f"   Error: {e}")

    print("\n" + "=" * 60)
    print("Demo completed")
    print("=" * 60 + "\n")


def print_help():
    """Print usage information"""
    print("""
Astra Gateway MCP Client Demo

Usage:
    python mcp_client_demo.py

Environment Variables:
    FEISHU_GATEWAY_API_KEY     Your API key (required)
    FEISHU_GATEWAY_API_SECRET  Your API secret (required)
    FEISHU_GATEWAY_BASE_URL    Gateway URL (default: http://localhost:8000)

Examples:
    # Set credentials and run
    export FEISHU_GATEWAY_API_KEY="your-key"
    export FEISHU_GATEWAY_API_SECRET="your-secret"
    python mcp_client_demo.py

    # With custom base URL
    export FEISHU_GATEWAY_BASE_URL="https://gateway.example.com"
    python mcp_client_demo.py
    """)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ["-h", "--help"]:
        print_help()
    else:
        asyncio.run(demo_workflow())
