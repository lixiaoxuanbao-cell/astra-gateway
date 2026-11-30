#!/usr/bin/env python3
"""
Astra Gateway WebSocket 接收服务启动脚本

直接启动飞书 WebSocket 客户端，避免循环导入。
"""

import sys
import os
from pathlib import Path
import logging
import signal
import asyncio
from threading import Thread, Event
import time
import json
from datetime import datetime
from typing import Optional

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# 必须在 import src 之前加载环境变量（crypto.py 在 import 时检查 ENCRYPTION_KEY）
import dotenv
dotenv.load_dotenv(project_root / ".env", override=False)

from src.core.database import get_db_session
from sqlalchemy.exc import IntegrityError
from src.models.received_message import ReceivedMessage as PGMessage
from src.models.consumer import Consumer
from src.models.bot import Bot
from src.core.channels import ChannelCode
from src.services.channels.feishu.websocket_client import FeishuWebSocketClient, WsBotRuntime
from src.services.channels.base.channel_adapter import UnifiedMessage, Attachment
from src.services.channels.feishu.attachment_downloader import AttachmentDownloader
import lark_oapi as lark

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# 全局变量
_shutdown_event = Event()
_client = None


# 附件目录（astra_gateway 自己的目录，与 docker 共享挂载卷对齐）
ATTACHMENTS_DIR = project_root / "data" / "attachments"
ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)

# Bot 凭证缓存
_bot_credentials = {}
_lark_clients = {}
# 附件下载器缓存: bot_name -> AttachmentDownloader
_attachment_downloaders = {}


def init_db():
    """使用统一的 PG 数据库，由主服务初始化"""
    pass


def get_lark_client(bot_name: str) -> lark.Client:
    """获取或创建 Lark 客户端"""
    if bot_name not in _lark_clients:
        if bot_name not in _bot_credentials:
            raise ValueError(f"Unknown bot: {bot_name}")

        app_id, app_secret = _bot_credentials[bot_name]
        _lark_clients[bot_name] = lark.Client.builder() \
            .app_id(app_id) \
            .app_secret(app_secret) \
            .timeout(30) \
            .build()

    return _lark_clients[bot_name]


def _get_attachment_downloader(bot_name: str) -> AttachmentDownloader:
    """
    获取或创建指定 Bot 的附件下载器

    参数：
        bot_name: Bot 名称

    返回：
        AttachmentDownloader 实例

    抛出：
        ValueError: Bot 凭证不存在
    """
    if bot_name not in _attachment_downloaders:
        lark_client = get_lark_client(bot_name)
        bot_dir = str(ATTACHMENTS_DIR / bot_name)
        _attachment_downloaders[bot_name] = AttachmentDownloader(
            lark_client=lark_client,
            base_dir=bot_dir,
        )
        logger.info("创建附件下载器: %s -> %s", bot_name, bot_dir)
    return _attachment_downloaders[bot_name]


def download_message_attachments(message: UnifiedMessage, bot_name: str) -> UnifiedMessage:
    """
    使用 AttachmentDownloader 下载消息中的附件（callback 层唯一下载入口）

    不修改原始 message，返回包含更新后附件信息的新 UnifiedMessage。
    下载失败的附件保留原始信息，不阻塞消息处理。

    参数：
        message: 统一消息对象
        bot_name: Bot 名称

    返回：
        新的 UnifiedMessage（附件已更新 local_path）
    """
    if not message.has_attachments():
        return message

    try:
        downloader = _get_attachment_downloader(bot_name)
    except ValueError as e:
        logger.error("无法创建下载器，跳过附件下载: %s", e)
        return message

    # 批量下载
    results = downloader.download_attachments(
        attachments=message.attachments,
        message_id=message.message_id,
        bot_name=bot_name,
    )

    # 根据下载结果构建新的附件列表（不可变模式）
    updated_attachments = _build_updated_attachments(message.attachments, results)

    # 路径文本组装已移至 RPA 层（path_assembler），此处不再拼接路径到 content
    return UnifiedMessage(
        message_id=message.message_id,
        channel_code=message.channel_code,
        sender_id=message.sender_id,
        content=message.content,
        message_type=message.message_type,
        timestamp=message.timestamp,
        attachments=updated_attachments,
        raw_data=message.raw_data,
    )


def _build_updated_attachments(
    originals: list,
    download_results: list,
) -> list:
    """
    根据下载结果构建更新后的附件列表

    使用 dataclasses.replace 保持不可变性。

    参数：
        originals: 原始附件列表
        download_results: 下载结果字典列表

    返回：
        更新后的附件列表
    """
    from dataclasses import replace

    updated = []
    for i, attachment in enumerate(originals):
        if i < len(download_results):
            result = download_results[i]
            local_path = result.get("local_path")
            if local_path:
                updated.append(replace(attachment, local_path=local_path))
                logger.info("附件下载成功: %s -> %s", attachment.filename, local_path)
            else:
                updated.append(attachment)
                logger.warning("附件下载失败: %s (status=%s)", attachment.filename, result.get("status"))
        else:
            updated.append(attachment)
    return updated


def _resolve_consumer_id(message: UnifiedMessage, bot_name: str, db) -> str:
    """动态解析消息应该路由给哪个 consumer"""
    from src.services.consumer_resolver import ConsumerResolver

    resolver = ConsumerResolver(db)

    # 使用标准四级优先级解析
    session_id = message.raw_data.get("session_id")
    consumer_id = resolver.resolve(bot_id=bot_name, session_id=session_id)

    if consumer_id:
        logger.info(f"[{bot_name}] Consumer resolved: {consumer_id}")
        return consumer_id

    # 兜底：system_receiver
    logger.warning(f"[{bot_name}] No consumer resolved, using system_receiver")
    consumer = db.query(Consumer).filter(Consumer.name == "system_receiver").first()
    if not consumer:
        consumer = Consumer(
            name="system_receiver",
            type="system",
            owner_name="System",
            owner_email="system@localhost",
            description="Default consumer for incoming messages"
        )
        db.add(consumer)
        db.commit()

    return consumer.consumer_id

def save_message_to_db(message: UnifiedMessage, bot_name: str, sender_type: str = "user") -> None:
    """保存消息到 PostgreSQL 数据库，确保包含完整的对话要素"""
    chat_id = message.raw_data.get("chat_id", "")
    received_at = datetime.now()  # 网关接收时间


    attachments = []
    if message.attachments:
        attachments = [att.to_dict() for att in message.attachments]

    # 提取发件人 (Sender)
    sender_id_val = message.sender_id
    if hasattr(sender_id_val, "open_id") and sender_id_val.open_id:
        sender_id_val = sender_id_val.open_id
    
    sender_display = str(sender_id_val)
    if sender_type in ("bot", "app"):
        sender_display = f"{bot_name}+{sender_type}"
    
    metadata = {
        'bot_name': bot_name,
        'sender_id': str(sender_id_val),
        'sender_display': sender_display,
        'receiver': f"{bot_name}@{chat_id}",
        'channel': 'feishu',
        'root_id': message.raw_data.get("root_id"),      # 原始根消息
        'parent_id': message.raw_data.get("parent_id"),  # 直属父消息
        'gateway_received_at': received_at.isoformat(),
        'platform_sent_at': message.timestamp.isoformat() if message.timestamp else received_at.isoformat()
    }

    # 判断是否需要工具模式
    TOOL_MODE_TYPES = {"image", "file", "audio", "media"}
    requires_tool_mode = (
        message.message_type in TOOL_MODE_TYPES or
        bool(message.attachments)
    )
    
    content = {
        "text": message.content or "",
        "attachments": attachments,
        "requires_tool_mode": requires_tool_mode,
        "sender_type": sender_type,
        "sender": sender_display,
        "receiver": f"{bot_name}",
        "channel": "feishu",
        "thread_id": message.raw_data.get("root_id") or message.message_id
    }

    try:
        with get_db_session() as db:
            consumer_id = _resolve_consumer_id(message, bot_name, db)
            
            exists = db.query(PGMessage).filter(PGMessage.message_id == message.message_id).first()
            if exists:
                return
                
            # 🚨 状态映射：机器人消息直接设为 completed，防止 RPA 处理形成死循环
            initial_status = "pending"
            if sender_type in ("bot", "app"):
                initial_status = "completed"
                logger.info(f"[{bot_name}] 消息入库并自动设为已完成 (sender_type={sender_type})")

            pg_msg = PGMessage(
                message_id=message.message_id,
                consumer_id=consumer_id,
                bot_id=bot_name,
                message_type=getattr(message.message_type, 'value', message.message_type),
                content=content,
                raw_content=json.dumps(metadata),
                chat_id=chat_id,
                sender_id=sender_display,  # 存储显示名称（包含 +bot 后缀）
                thread_id=message.raw_data.get("root_id") or message.message_id, # 会话归集关键点
                status=initial_status,
                created_at=message.timestamp if message.timestamp else received_at,
                has_attachments=bool(attachments),
                attachments=attachments,
                parent_id=message.raw_data.get("parent_id"),
                chat_type=message.raw_data.get("chat_type", "p2p"),
                sender_name=message.raw_data.get("sender_name", ""),
                channel_code=message.channel_code,
                session_id=message.raw_data.get("session_id")  # ✅ 添加 session_id 保存
            )
            
            # 如果是机器人消息，记录完成时间
            if initial_status == "completed":
                pg_msg.delivered_at = received_at
                
            db.add(pg_msg)
            db.commit()
            
            # 打印包含会话信息的日志，方便追踪
            log_detail = f"Sender: {sender_display}, Status: {initial_status}"
            if pg_msg.thread_id != pg_msg.message_id:
                log_detail += f", Thread: {pg_msg.thread_id}"
            
            logger.info(f"[{bot_name}] 对话记录已更新: {message.message_id} ({log_detail})")
    except IntegrityError:
        pass
    except Exception as e:
        logger.error(f"保存消息失败: {e}")


def create_message_callback():
    """创建消息回调函数（从消息中获取 bot_name）"""
    def callback(message: UnifiedMessage) -> None:
        """处理接收到的消息"""
        # 从消息 raw_data 获取 bot_name，不依赖环境变量默认值
        bot_name = message.raw_data.get("bot_name", "unknown")
        logger.info(f"[{bot_name}] 收到消息: {message.message_id}")

        # 如果有附件，通过 AttachmentDownloader 统一下载
        if message.has_attachments():
            logger.info(f"[{bot_name}] 附件下载: {len(message.attachments)} 个")
            message = download_message_attachments(message, bot_name)

        # 获取发送者类型
        sender_type = message.raw_data.get("sender_type", "user")
        logger.info(f"[{bot_name}] 判定消息来源: {sender_type}")

        save_message_to_db(message, bot_name, sender_type=sender_type)
    return callback


def signal_handler(sig, frame):
    """信号处理 — 设置 shutdown event，让主线程自然退出"""
    global _client
    sig_name = signal.Signals(sig).name
    logger.info(f"收到 {sig_name}，正在关闭服务...")
    _shutdown_event.set()
    if _client:
        _client.stop()


def main():
    """启动 WebSocket 接收服务"""
    global _running, _client

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    logger.info("=" * 50)
    logger.info("启动 Astra Gateway WebSocket 接收服务")
    logger.info("=" * 50)

    # 配置文件路径
    env_path = project_root / ".env"

    # **在最开始加载环境变量**
    import dotenv
    dotenv.load_dotenv(env_path)
    logger.info(f"环境变量已加载: {env_path}")

    # 初始化数据库
    init_db()

    bot_configs = []
    logger.info("正在从数据库加载 Bot 凭证...")
    try:
        with get_db_session() as db:
            active_bots = db.query(Bot).filter(
                Bot.status == 'active', 
                Bot.channel_code == ChannelCode.FEISHU.value
            ).all()
            logger.info(f"Found {len(active_bots)} active Feishu bots from DB")
            
            for bot in active_bots:
                app_id = bot.app_id
                app_secret = bot.get_app_secret()
                chat_id = bot.default_chat_id or ""

                if app_id and app_secret:
                    _bot_credentials[bot.bot_id] = (app_id, app_secret)
                    bot_configs.append(WsBotRuntime(
                        name=bot.bot_id,
                        app_id=app_id,
                        app_secret=app_secret,
                        chat_id=chat_id
                    ))
                    logger.info(f"Loaded bot config from DB: {bot.bot_id} (chat_id={'yes' if chat_id else 'no'})")
                else:
                    logger.warning(f"Bot '{bot.bot_id}' is missing credentials")
    except Exception as e:
        logger.error(f"从数据库加载 Bot 失败: {e}")
        sys.exit(1)

    # 创建消息回调（从消息中获取 bot_name）
    message_callback = create_message_callback()

    # 创建飞书 WebSocket 客户端
    _client = FeishuWebSocketClient(
        bot_configs=bot_configs,
        message_callback=message_callback,
    )

    # 启动 WebSocket 连接
    logger.info("正在启动 WebSocket 连接...")
    try:
        _client.start()

        logger.info("=" * 50)
        logger.info("WebSocket 接收服务已启动")
        bot_names = ", ".join(b.name for b in bot_configs)
        logger.info(f"监听的消息 Bot: {bot_names}")
        logger.info(f"消息数据库: PostgreSQL (astra_gateway)")
        logger.info("=" * 50)
        logger.info("按 Ctrl+C 停止服务")
        logger.info("")

        # 主线程阻塞等待 shutdown 信号，不再用 while+sleep
        _shutdown_event.wait()

    except Exception as e:
        logger.error(f"服务异常: {e}")
    finally:
        if _client:
            _client.stop()
        logger.info("服务已停止")


if __name__ == "__main__":
    main()
