#!/usr/bin/env python3
"""
检查PostgreSQL数据库中的消息
"""
import sys
from pathlib import Path
import os
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.core.database import get_db_session
from src.models.received_message import ReceivedMessage as PGMessage
from datetime import datetime, timedelta

def check_messages():
    """检查消息"""
    try:
        with get_db_session() as db:
            # 统计各状态消息数
            pending_count = db.query(PGMessage).filter(PGMessage.status == "pending").count()
            completed_count = db.query(PGMessage).filter(PGMessage.status == "completed").count()
            timeout_count = db.query(PGMessage).filter(PGMessage.status == "timeout").count()

            print(f"消息状态统计:")
            print(f"  pending:   {pending_count}")
            print(f"  completed: {completed_count}")
            print(f"  timeout:   {timeout_count}")
            print()

            # 获取最近的pending消息
            recent_pending = (
                db.query(PGMessage)
                .filter(PGMessage.status == "pending")
                .order_by(PGMessage.created_at.desc())
                .limit(10)
                .all()
            )

            if recent_pending:
                print(f"最近 {len(recent_pending)} 条 pending 消息:")
                for msg in recent_pending:
                    text = msg.content.get('text', '')[:50] if msg.content else ''
                    print(f"  [{msg.message_id}] bot={msg.bot_id}, chat={msg.chat_id}, text='{text}'")
            else:
                print("没有 pending 消息")
            print()

            # 检查最近10分钟的消息
            time_threshold = datetime.now() - timedelta(minutes=10)
            recent_messages = (
                db.query(PGMessage)
                .filter(PGMessage.created_at >= time_threshold)
                .order_by(PGMessage.created_at.desc())
                .limit(20)
                .all()
            )

            print(f"最近10分钟的消息 ({len(recent_messages)} 条):")
            for msg in recent_messages:
                text = msg.content.get('text', '')[:30] if msg.content else ''
                print(f"  [{msg.status}] {msg.created_at.strftime('%H:%M:%S')} - {text}")

            # 检查是否有重复的消息
            print()
            print("检查重复消息:")
            duplicate_query = """
                SELECT text, COUNT(*) as count
                FROM received_messages
                WHERE created_at >= %s
                GROUP BY text
                HAVING COUNT(*) > 1
                ORDER BY count DESC
                LIMIT 10
            """
            duplicates = db.execute(
                duplicate_query, (time_threshold,)
            ).fetchall()

            if duplicates:
                print(f"发现 {len(duplicates)} 种重复消息:")
                for text, count in duplicates:
                    print(f"  '{text[:30]}...': {count}次")
            else:
                print("没有重复消息")

    except Exception as e:
        print(f"错误: {e}")

if __name__ == "__main__":
    check_messages()
