#!/usr/bin/env python3
"""
Example MCP Client for Astra Gateway
Demonstrates how to interact with the MCP Server using stdio transport
"""

import asyncio
import json
import sys
from typing import Any, Dict


class MCPClient:
    """
    Simple MCP Client that communicates over stdio
    """

    def __init__(self):
        self.request_id = 0

    def _create_request(self, method: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        """Create a JSON-RPC request"""
        self.request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self.request_id,
            "method": method
        }
        if params:
            request["params"] = params
        return request

    async def send_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """
        Send a request to the MCP server and get response
        This is a simplified version for demonstration
        """
        # In a real implementation, this would use subprocess to communicate
        # with the MCP server via stdin/stdout
        request_json = json.dumps(request)
        print(f"Sending request: {request_json}")
        # Simulated response
        return {
            "jsonrpc": "2.0",
            "id": request["id"],
            "result": {
                "content": [{
                    "type": "text",
                    "text": json.dumps({"success": True, "message": "Simulated response"}, indent=2)
                }]
            }
        }


async def example_register_consumer():
    """Example: Register a new consumer"""
    client = MCPClient()

    request = client._create_request(
        "tools/call",
        {
            "name": "register_consumer",
            "arguments": {
                "name": "example-consumer",
                "type": "custom_bot",
                "owner_name": "Example User",
                "owner_email": "user@example.com",
                "description": "An example consumer for testing",
                "allowed_bots": ["nebula", "ops"],
                "permissions": ["send_message", "read_messages"],
                "rate_limit": 100
            }
        }
    )

    response = await client.send_request(request)
    print("Response:", json.dumps(response, indent=2))


async def example_send_message():
    """Example: Send a message"""
    client = MCPClient()

    request = client._create_request(
        "tools/call",
        {
            "name": "send_message",
            "arguments": {
                "api_key": "your-api-key",
                "api_secret": "your-api-secret",
                "bot_id": "nebula",
                "message_type": "text",
                "content": {
                    "text": "Hello from MCP Client!"
                }
            }
        }
    )

    response = await client.send_request(request)
    print("Response:", json.dumps(response, indent=2))


async def example_get_status():
    """Example: Get gateway status"""
    client = MCPClient()

    request = client._create_request(
        "tools/call",
        {
            "name": "get_status",
            "arguments": {
                "admin_token": "admin-secret-token"
            }
        }
    )

    response = await client.send_request(request)
    print("Response:", json.dumps(response, indent=2))


async def example_validate_access():
    """Example: Validate consumer access"""
    client = MCPClient()

    request = client._create_request(
        "tools/call",
        {
            "name": "validate_access",
            "arguments": {
                "api_key": "your-api-key",
                "api_secret": "your-api-secret",
                "bot_id": "nebula",
                "permission": "send_message"
            }
        }
    )

    response = await client.send_request(request)
    print("Response:", json.dumps(response, indent=2))


async def example_list_tools():
    """Example: List available tools"""
    client = MCPClient()

    request = client._create_request("tools/list")

    response = await client.send_request(request)
    print("Response:", json.dumps(response, indent=2))


async def main():
    """Run all examples"""
    print("=" * 60)
    print("MCP Client Examples for Astra Gateway")
    print("=" * 60)
    print()

    print("Example 1: List Available Tools")
    print("-" * 60)
    await example_list_tools()
    print()

    print("Example 2: Register a New Consumer")
    print("-" * 60)
    await example_register_consumer()
    print()

    print("Example 3: Send a Message")
    print("-" * 60)
    await example_send_message()
    print()

    print("Example 4: Get Gateway Status")
    print("-" * 60)
    await example_get_status()
    print()

    print("Example 5: Validate Consumer Access")
    print("-" * 60)
    await example_validate_access()
    print()


if __name__ == "__main__":
    asyncio.run(main())
