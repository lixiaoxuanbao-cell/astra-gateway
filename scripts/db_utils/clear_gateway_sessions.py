#!/usr/bin/env python3
"""
清空 Gateway Sessions 数据库记录

用法:
    python clear_gateway_sessions.py           # 交互式确认
    python clear_gateway_sessions.py --force   # 强制删除，无需确认
"""
import sys
import argparse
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

def clear_sessions(force=False):
    """清空Gateway Sessions"""
    try:
        with get_db_session() as db:
            # 先统计数量
            count = db.query(GatewaySession).count()
            print(f"当前 Gateway Sessions 数量: {count}")

            if count == 0:
                print("没有记录需要删除")
                return

            # 非强制模式需要确认
            if not force:
                confirm = input(f"确定要删除所有 {count} 条记录吗? (yes/no): ")
                if confirm.lower() != "yes":
                    print("操作已取消")
                    return

            # 删除所有记录
            deleted = db.query(GatewaySession).delete()
            db.commit()
            print(f"✅ 成功删除 {deleted} 条 Gateway Sessions 记录")

    except Exception as e:
        print(f"错误: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='清空 Gateway Sessions 数据库记录')
    parser.add_argument('--force', action='store_true', help='强制删除，无需确认')
    args = parser.parse_args()

    clear_sessions(force=args.force)
