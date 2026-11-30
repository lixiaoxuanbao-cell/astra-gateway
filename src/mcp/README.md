# Astra Gateway MCP Server

Model Context Protocol (MCP) Server implementation for Astra Gateway using stdio transport.

## Overview

This MCP Server provides standardized access to Astra Gateway services through the Model Context Protocol. It implements JSON-RPC 2.0 over stdio transport, allowing AI assistants and other MCP clients to interact with the gateway.

## Features

- **Consumer Management**: Register and manage gateway consumers
- **Message Sending**: Send messages through Feishu bots
- **Status Monitoring**: Get gateway and consumer status
- **Access Control**: Validate permissions and access rights
- **Stdio Transport**: Lightweight communication protocol

## Available Tools

### 1. register_consumer
Register a new consumer to Astra Gateway.

**Parameters:**
- `name` (string, required): Unique consumer name
- `type` (string, required): Consumer type (e.g., skill_radar, feed_bot_a)
- `owner_name` (string, required): Owner's name
- `owner_email` (string, required): Owner's email
- `description` (string, optional): Consumer description
- `webhook_url` (string, optional): Webhook URL for callbacks
- `allowed_bots` (array, optional): List of accessible bot IDs
- `permissions` (array, optional): List of granted permissions
- `rate_limit` (integer, optional): Rate limit per minute

**Returns:**
```json
{
  "success": true,
  "consumer_id": "string",
  "api_key": "string",
  "api_secret": "string",
  "status": "registered"
}
```

### 2. send_message
Send a message through Astra Gateway.

**Parameters:**
- `api_key` (string, required): Consumer API Key
- `api_secret` (string, required): Consumer API Secret
- `bot_id` (string, required): Target Bot ID
- `message_type` (string, required): Message type (text, card, or file)
- `content` (object, required): Message content
- `chat_id` (string, optional): Chat ID for group messages
- `thread_id` (string, optional): Thread ID for threaded conversations

**Returns:**
```json
{
  "success": true,
  "message_id": "string",
  "status": "sent",
  "sent_at": "ISO8601 datetime"
}
```

### 3. get_status
Get gateway status information.

**Parameters:**
- `admin_token` (string, required): Admin authorization token
- `consumer_id` (string, optional): Get status for specific consumer

**Returns:**
```json
{
  "success": true,
  "gateway_status": "healthy",
  "consumers": {"total": 10, "active": 8},
  "messages": {"total": 1000},
  "bots": {
    "nebula": "connected",
    "ops": "connected",
    ...
  }
}
```

### 4. get_consumer_info
Retrieve consumer information using API credentials.

**Parameters:**
- `api_key` (string, required): Consumer API Key
- `api_secret` (string, required): Consumer API Secret

**Returns:**
```json
{
  "success": true,
  "consumer": {
    "consumer_id": "string",
    "name": "string",
    "type": "string",
    "status": "active",
    ...
  }
}
```

### 5. validate_access
Validate consumer access permissions.

**Parameters:**
- `api_key` (string, required): Consumer API Key
- `api_secret` (string, required): Consumer API Secret
- `bot_id` (string, required): Bot ID to check access for
- `permission` (string, optional): Specific permission to check

**Returns:**
```json
{
  "success": true,
  "can_access": true,
  "consumer_id": "string",
  "bot_id": "string",
  "permission": "send_message",
  "allowed_bots": [...],
  "permissions": [...]
}
```

## Installation

1. Install dependencies:
```bash
pip install -r requirements.txt
```

2. The MCP server will be available at `src.mcp.mcp_server`

## Usage

### Running the Server

```bash
python -m src.mcp.mcp_server
```

The server will listen for JSON-RPC requests on stdin and respond on stdout.

### Example Request/Response

**Request:**
```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "register_consumer",
    "arguments": {
      "name": "my-consumer",
      "type": "custom_bot",
      "owner_name": "John Doe",
      "owner_email": "john@example.com"
    }
  }
}
```

**Response:**
```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"success\": true, \"consumer_id\": \"...\", ...}"
      }
    ]
  }
}
```

## Architecture

```
src/mcp/
├── mcp_server.py       # Main MCP server implementation
├── gateway_tools.py    # Tool definitions and business logic
├── service_discovery.py # Service discovery utilities
└── tools/
    ├── __init__.py
    ├── consumer_tools.py   # Consumer management tools
    └── message_tools.py    # Message operation tools
```

## Protocol Compliance

This server implements:
- **JSON-RPC 2.0**: For request/response messaging
- **MCP Protocol**: Model Context Protocol specification
- **Stdio Transport**: Standard input/output for communication

## Testing

Run tests with:
```bash
pytest tests/test_mcp_server.py -v
```

## Security Notes

- Always use secure API credentials in production
- The admin token should be properly configured
- Rate limiting is enforced per consumer
- Sensitive data (api_secret) is never returned in consumer info

## Error Handling

The server returns JSON-RPC error responses for:
- Invalid method calls
- Missing required parameters
- Authentication failures
- Authorization failures
- Internal server errors

Error codes follow JSON-RPC 2.0 specification:
- `-32601`: Method not found
- `-32602`: Invalid params
- `-32603`: Internal error
