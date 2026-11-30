#!/usr/bin/env python3
"""
Simple MCP Connection Test

Tests the connection to Astra Gateway MCP service.
This is a minimal example for testing connectivity.

Usage:
    python test_mcp_connection.py
"""

import os
import sys
import json

# Add parent directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def test_mcp_connection():
    """Test MCP connection with minimal dependencies"""

    print("Testing Astra Gateway MCP Connection")
    print("=" * 50)

    # Get configuration
    base_url = os.getenv("FEISHU_GATEWAY_BASE_URL", "http://localhost:8000")
    api_key = os.getenv("FEISHU_GATEWAY_API_KEY")
    api_secret = os.getenv("FEISHU_GATEWAY_API_SECRET")

    if not api_key or not api_secret:
        print("\nError: Please set FEISHU_GATEWAY_API_KEY and FEISHU_GATEWAY_API_SECRET")
        print("\nSet them like this:")
        print("  export FEISHU_GATEWAY_API_KEY='your-key'")
        print("  export FEISHU_GATEWAY_API_SECRET='your-secret'")
        return False

    print(f"\nConfiguration:")
    print(f"  Base URL: {base_url}")
    print(f"  API Key: {api_key[:10]}..." if len(api_key) > 10 else f"  API Key: {api_key}")
    print(f"  API Secret: {'*' * 10}")

    # Test 1: Import MCP modules
    print("\n[1/2] Testing MCP module import...")
    try:
        from src.mcp.service_discovery import MCPServiceDiscovery
        print("  MCP modules imported successfully")
    except ImportError as e:
        print(f"  Import failed: {e}")
        print("  Make sure you're running from the project root")
        return False

    # Test 2: Check gateway availability
    print("\n[2/2] Testing gateway connectivity...")
    try:
        import requests
        response = requests.get(f"{base_url}/health", timeout=5)
        if response.status_code == 200:
            print(f"  Gateway is reachable: {base_url}")
            print(f"  Status: {response.json()}")
        else:
            print(f"  Gateway returned status {response.status_code}")
    except requests.exceptions.ConnectionError:
        print(f"  Cannot connect to gateway at {base_url}")
        print(f"  Make sure the gateway is running")
        return False
    except Exception as e:
        print(f"  Connection test failed: {e}")
        return False

    print("\n" + "=" * 50)
    print("All tests passed!")
    print("\nNext steps:")
    print("  1. Run the full demo: python examples/mcp_client_demo.py")
    print("  2. Read the quick start: docs/MCP_QUICKSTART.md")
    print("  3. Check full docs: docs/MCP_INTEGRATION.md")

    return True


if __name__ == "__main__":
    success = test_mcp_connection()
    sys.exit(0 if success else 1)
