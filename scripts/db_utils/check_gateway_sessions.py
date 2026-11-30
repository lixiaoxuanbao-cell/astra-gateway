#!/usr/bin/env python3
"""
检查Gateway Sessions数据库记录
"""
import sys
from pathlib import Path
import os
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

# 添加项目根目录到 Python 路径
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.database import get_db_session
from src.models.gateway_session import GatewaySession
from datetime import datetime, timedelta

def check_sessions():
    """检查Gateway Sessions"""
    try:
        with get_db_session() as db:
            # 统计各状态会话数
            total_count = db.query(GatewaySession).count()

            # 按状态统计
            from sqlalchemy import func
            status_counts = (
                db.query(GatewaySession.status, func.count(GatewaySession.id))
                .group_by(GatewaySession.status)
                .all()
            )

            print(f"Gateway Sessions 统计:")
            print(f"  总计: {total_count}")
            print()
            print(f"  按状态分布:")
            for status, count in status_counts:
                print(f"    {status}: {count}")
            print()

            # 获取最近的会话
            recent_sessions = (
                db.query(GatewaySession)
                .order_by(GatewaySession.created_at.desc())
                .limit(20)
                .all()
            )

            if recent_sessions:
                print(f"最近 {len(recent_sessions)} 条会话记录:")
                print(f"{'session_id':<40} | {'bot_id':<10} | {'chat_id':<12} | {'status':<8} | {'created_at'}")
                print("-" * 120)
                for sess in recent_sessions:
                    created_str = sess.created_at.strftime('%Y-%m-%d %H:%M:%S') if sess.created_at else '-'
                    chat_id_display = sess.chat_id[:12] if sess.chat_id else '-'
                    if len(chat_id_display) < len(sess.chat_id or ''):
                        chat_id_display += '...'
                    print(f"{sess.session_id:<40} | {sess.bot_id:<10} | {chat_id_display:<12} | {sess.status:<8} | {created_str}")
            else:
                print("没有会话记录")
            print()

            # 检查活跃会话
            active_sessions = (
                db.query(GatewaySession)
                .filter(GatewaySession.status == "active")
                .order_by(GatewaySession.last_active_at.desc())
                .all()
            )

            if active_sessions:
                print(f"活跃会话 ({len(active_sessions)} 条):")
                for sess in active_sessions:
                    last_active = sess.last_active_at.strftime('%Y-%m-%d %H:%M:%S') if sess.last_active_at else '-'
                    print(f"  - {sess.session_id}")
                    print(f"    bot_id: {sess.bot_id}, chat_id: {sess.chat_id}")
                    print(f"    consumer_id: {sess.consumer_id}")
                    print(f"    consumer_session_id: {sess.consumer_session_id}")
                    print(f"    pid: {sess.pid}")
                    print(f"    last_active: {last_active}")
                    print()
            else:
                print("没有活跃会话")
            print()

    except Exception as e:
        print(f"错误: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    check_sessions()
