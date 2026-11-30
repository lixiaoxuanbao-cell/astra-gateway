#!/usr/bin/env python3
"""
Test script for Astra Gateway message sending.
IMPORTANT: This is only for testing purposes. Use MCP service for production.
"""

from src.services.sender_service import get_sender_service
from src.services.sender_service import SendMessage, MessageType

sender = get_sender_service()
sender.initialize_from_config()

# TODO: Configure test message here
msg = SendMessage(
    message_type=MessageType.TEXT,
    content='Test message from Astra Gateway',
    chat_id=None  # Specify target chat_id if needed
)

result = sender.send('astra', msg)
print(f'Sent: {result.success}')
if not result.success:
    print(f'Error: {result.error_message}')
