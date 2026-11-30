#!/usr/bin/env python3
"""
Relay Long-Polling Listener
Blocks until a pending message is found in PostgreSQL for consumer_id 'antigravity' or its mapped consumer_id / bot_id 'ops', or until timeout.
"""

import os
import sys
import time
import json
import psycopg2
from pathlib import Path

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
)
TIMEOUT = int(sys.argv[1]) if len(sys.argv) > 1 else 60

start = time.time()
conn = psycopg2.connect(DATABASE_URL)
cur = conn.cursor()

found_events = []
while time.time() - start < TIMEOUT:
    # 铁律：Agent relay 巡航仅消费 ops 机器人会话；其他 bot（含未来新接入消费者）一律不取
    cur.execute("""
        SELECT id, message_id, bot_id, message_type, content, sender_id, chat_id, created_at
        FROM received_messages
        WHERE bot_id = 'ops' AND status = 'pending'
        ORDER BY created_at ASC
        LIMIT 5
    """)
    rows = cur.fetchall()
    if rows:
        ids = [r[0] for r in rows]
        # Mark as completed/sent
        cur.execute("UPDATE received_messages SET status = 'completed' WHERE id = ANY(%s)", (ids,))
        conn.commit()
        for r in rows:
            content_val = r[4]
            # Check for mode switch commands in content
            text = ""
            if isinstance(content_val, dict):
                text = content_val.get("text", "")
            elif isinstance(content_val, str):
                try:
                    parsed = json.loads(content_val)
                    if isinstance(parsed, dict):
                        text = parsed.get("text", "")
                    else:
                        text = content_val
                except Exception:
                    text = content_val

            found_events.append({
                "message_id": r[1],
                "bot_id": r[2],
                "message_type": r[3],
                "content": content_val,
                "text": text,
                "sender_id": r[5],
                "chat_id": r[6],
                "created_at": str(r[7])
            })
        break
    time.sleep(0.3)

conn.close()

result = {
    "success": True,
    "has_events": len(found_events) > 0,
    "events": found_events,
    "count": len(found_events)
}
print(json.dumps(result, ensure_ascii=False))
