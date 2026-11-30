---
title: Examples Directory
source: examples/README.md
type: ops
status: active
version: "1.0"
created: 2026-03-03
updated: 2026-03-03
owner: feishu_gateway
project: feishu_gateway
---

# Astra Gateway Examples

This directory contains example code and configurations for integrating with the Astra Gateway MCP service.

## Files

### mcp_client_demo.py
A Python client demonstrating how to use the MCP tools from Astra Gateway.

**Features:**
- Complete MCPClient class for tool execution
- Convenience methods for common operations
- Async/sync HTTP client support
- Comprehensive error handling
- Demo workflow showing typical usage

**Usage:**
```bash
# Set your credentials
export FEISHU_GATEWAY_API_KEY="your-api-key"
export FEISHU_GATEWAY_API_SECRET="your-api-secret"

# Run the demo
python mcp_client_demo.py
```

### claude_desktop_config.json
Example configuration for connecting Astra Gateway MCP tools to Claude Desktop.

**Usage:**
1. Copy the file to your Claude Desktop config location:
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`

2. Update the `env` section with your credentials:
   - `FEISHU_GATEWAY_API_KEY`: Your API key
   - `FEISHU_GATEWAY_API_SECRET`: Your API secret
   - `FEISHU_GATEWAY_BASE_URL`: Gateway URL (default: http://localhost:8000)

3. Restart Claude Desktop

## MCP Tools Available

See the [MCP Integration Guide](../docs/MCP_INTEGRATION.md) for complete documentation of available tools:

- `register_consumer` - Register a new consumer
- `send_message` - Send messages through the gateway
- `get_consumer_info` - Get consumer information
- `get_message_history` - Retrieve message history
- `validate_access` - Validate access permissions
- `rotate_api_keys` - Rotate API credentials
- `get_gateway_status` - Get gateway status (admin only)

## Requirements

```bash
pip install httpx  # For async support
# or
pip install requests  # For sync requests
```

## Support

For more information, see:
- [MCP Integration Guide](../docs/MCP_INTEGRATION.md)
- [Main Documentation](../docs/)
- [API Documentation](http://localhost:8000/docs)
