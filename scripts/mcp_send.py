#!/usr/bin/env python3
import sys
import json
import subprocess
import os
from pathlib import Path
import time

def send_message(bot_id, chat_id, text):
    payload = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "send_message",
            "arguments": {
                "api_key": os.environ.get("FEISHU_APP_ID", ""),
                "api_secret": os.environ.get("FEISHU_APP_SECRET", ""),
                "bot_id": bot_id,
                "chat_id": chat_id,
                "message_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False)
            }
        }
    }
    
    env = os.environ.copy()
    try:
        proc = subprocess.Popen(
            [str(Path(__file__).resolve().parent.parent / "start_mcp.sh")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env
        )
        # Send initialization
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "cli", "version": "1.0.0"}
            }
        }
        
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()
        
        # Wait for initialize response
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                data = json.loads(line.strip())
                if data.get("id") == 1:
                    break
            except:
                pass
                
        # Send initialized notification
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()
        
        # Send the actual tools/call
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
        
        # Wait for the tool response
        success = False
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                data = json.loads(line.strip())
                if data.get("id") == 2:
                    print(json.dumps(data))
                    success = True
                    break
            except:
                pass
                
        proc.terminate()
        return success
        
    except Exception as e:
        print(f"Error: {e}")
        return False

if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Usage: mcp_send.py <bot_id> <chat_id> <text>")
        sys.exit(1)
    
    send_message(sys.argv[1], sys.argv[2], sys.argv[3])
