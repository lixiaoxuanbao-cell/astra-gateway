#!/usr/bin/env python3
"""
Relay Background Daemon Process
Continuous background worker for Astra Gateway Relay Event Bus.
Polls PostgreSQL for pending messages for 'antigravity' / 'ops',
processes events, logs them to logs/relay_daemon.log, and sends desktop notifications.
"""

import os
import sys
import time
import json
import signal
import logging
from pathlib import Path
import psycopg2
from psycopg2.extras import RealDictCursor

# Path configuration
PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "relay_daemon.log"
PID_FILE = PROJECT_ROOT / "data" / "relay_daemon.pid"
PID_FILE.parent.mkdir(parents=True, exist_ok=True)

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("relay_daemon")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
)

running = True


def signal_handler(signum, frame):
    global running
    logger.info(f"Received signal {signum}, stopping Relay Daemon gracefully...")
    running = False


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def send_macos_notification(title: str, text: str):
    """Optional macOS Notification for incoming relay messages"""
    try:
        clean_title = title.replace('"', '\\"').replace("'", "")
        clean_text = text.replace('"', '\\"').replace("'", "")
        cmd = f'osascript -e \'display notification "{clean_text}" with title "{clean_title}"\''
        os.system(cmd)
    except Exception as e:
        logger.debug(f"Failed to send desktop notification: {e}")


def main():
    global running
    # Record PID
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))

    logger.info(f"🚀 Relay Daemon started (PID: {os.getpid()})")
    logger.info(f"Connecting to database: {DATABASE_URL.split('@')[-1]}")

    conn = None
    try:
        conn = psycopg2.connect(DATABASE_URL)
        conn.autocommit = True
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # 铁律：Agent relay 巡航仅消费 ops 机器人会话；其他 bot（含未来新接入消费者）一律不取
        logger.info("Relay cruise restricted to bot_id='ops' pending messages only")

        poll_count = 0
        while running:
            try:
                cur.execute("""
                    SELECT id, message_id, bot_id, message_type, content, sender_id, chat_id, created_at
                    FROM received_messages
                    WHERE bot_id = 'ops' AND status = 'pending'
                    ORDER BY created_at ASC
                    LIMIT 10
                """)
                rows = cur.fetchall()

                if rows:
                    ids = [r["id"] for r in rows]
                    # Update status to completed
                    cur.execute("UPDATE received_messages SET status = 'completed', delivered_at = NOW() WHERE id = ANY(%s)", (ids,))
                    for r in rows:
                        msg_id = r["message_id"]
                        sender = r["sender_id"]
                        content = r["content"]
                        msg_type = r["message_type"]
                        logger.info(f"📨 [Relay Event Received] ID={msg_id} | Sender={sender} | Type={msg_type} | Content={content}")
                        # If content contains text, extract preview
                        text_preview = ""
                        if isinstance(content, dict):
                            text_preview = content.get("text") or content.get("title") or json.dumps(content, ensure_ascii=False)
                        else:
                            text_preview = str(content)
                        send_macos_notification("Astra Relay 消息", f"{sender}: {text_preview[:80]}")

                poll_count += 1
                if poll_count % 120 == 0:  # Log heartbeat every ~60s
                    logger.debug("Heartbeat: Relay Daemon is actively monitoring...")

                time.sleep(0.5)

            except psycopg2.OperationalError as e:
                logger.error(f"Database connection lost: {e}. Reconnecting in 3s...")
                time.sleep(3)
                try:
                    conn = psycopg2.connect(DATABASE_URL)
                    conn.autocommit = True
                    cur = conn.cursor(cursor_factory=RealDictCursor)
                    logger.info("Database reconnected successfully.")
                except Exception as ex:
                    logger.error(f"Reconnection failed: {ex}")
            except Exception as e:
                logger.error(f"Error during relay poll loop: {e}", exc_info=True)
                time.sleep(1)

    except Exception as e:
        logger.error(f"Fatal error in Relay Daemon: {e}", exc_info=True)
    finally:
        if conn and not conn.closed:
            conn.close()
        if PID_FILE.exists():
            PID_FILE.unlink(missing_ok=True)
        logger.info("🛑 Relay Daemon stopped.")


if __name__ == "__main__":
    main()
