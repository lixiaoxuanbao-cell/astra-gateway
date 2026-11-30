#!/usr/bin/env python3
"""
注册 Astra Bot 到 astra_gateway

通过系统正常的 Bot 管理流程注册 astra bot，
包含完整的飞书凭证信息。
"""

import os
import sys
from pathlib import Path

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.models.bot import Bot
from src.core.channels import ChannelCode

# 加载环境变量
load_dotenv(project_root / "config" / ".env")


def register_astra_bot():
    """注册 astra bot 到数据库"""

    # 环境和配置路径
    project_root = Path(__file__).parent.parent
    feishu_env_path = project_root / ".env"

    # 手动解析 .env 文件
    feishu_env = {}
    if feishu_env_path.exists():
        with open(feishu_env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    feishu_env[key.strip()] = value.strip()

    app_id = feishu_env.get("FEISHU_APP_ID")
    app_secret = feishu_env.get("FEISHU_APP_SECRET")

    if not app_id or not app_secret:
        print("❌ 飞书凭证未配置")
        print(f"   FEISHU_APP_ID: {app_id}")
        print(f"   FEISHU_APP_SECRET: {'已设置' if app_secret else '未设置'}")
        return False

    # 从 bot_config.json 获取 chat_id
    import json
    bot_config_path = project_root / "configs" / "bot_config.json"
    with open(bot_config_path) as f:
        bot_config = json.load(f)

    chat_id = bot_config.get("bots", {}).get("astra", {}).get("chat_id") or \
              bot_config.get("bots", {}).get("nebula", {}).get("chat_id")

    if not chat_id:
        print("❌ chat_id (astra 或 nebula) 未在 bot_config.json 中配置")
        return False

    # 数据库连接
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql://postgres:postgres@localhost:5432/astra_gateway"
    )

    engine = create_engine(database_url)
    Session = sessionmaker(bind=engine)
    session = Session()

    try:
        # 检查 astra bot 是否已存在
        existing_bot = session.query(Bot).filter(Bot.bot_id == "astra").first()

        if existing_bot:
            # 更新现有 bot
            print(f"更新现有 astra bot...")
            existing_bot.app_id = app_id
            existing_bot.set_app_secret(app_secret)
            existing_bot.default_chat_id = chat_id
            existing_bot.status = "active"
            existing_bot.supports_card = True
            existing_bot.supports_text = True
            existing_bot.supports_markdown = True
            existing_bot.channel_code = ChannelCode.FEISHU
            existing_bot.channel_name = "feishu"

        else:
            # 创建新 bot
            print(f"注册新 astra bot...")
            bot = Bot(
                bot_id="astra",
                name="Astra",
                description="Astra Gateway 默认飞书 Bot",
                channel_code=ChannelCode.FEISHU,
                channel_name="feishu",
                app_id=app_id,
                default_chat_id=chat_id,
                status="active",
                supports_card=True,
                supports_text=True,
                supports_markdown=True,
                created_by="system"
            )
            bot.set_app_secret(app_secret)
            session.add(bot)

        session.commit()

        print("✅ astra bot 注册成功")
        print(f"   bot_id: astra")
        print(f"   app_id: {app_id}")
        print(f"   chat_id: {chat_id}")
        print(f"   status: active")

        return True

    except Exception as e:
        session.rollback()
        print(f"❌ 注册失败: {e}")
        return False

    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    success = register_astra_bot()
    sys.exit(0 if success else 1)
