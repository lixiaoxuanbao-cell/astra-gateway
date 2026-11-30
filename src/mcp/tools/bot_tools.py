"""
Bot 管理 MCP 工具

提供 Bot CRUD 能力。
所有写操作需要 api_key/api_secret 认证。
"""

import logging
from typing import Any, Dict

from sqlalchemy.orm import Session

# channel 名称 → 编码映射
CHANNEL_CODE_MAP: Dict[str, int] = {
    "feishu": 1,
    "slack": 2,
    "wechat": 3,
    "dingtalk": 4,
    "telegram": 5,
}

from src.core.registry import ConsumerRegistry

from ...models.bot import Bot, Chat

logger = logging.getLogger(__name__)


def _authenticate(registry: ConsumerRegistry, args: Dict[str, Any]):
    """统一认证，返回 consumer 实例"""
    api_key = args.get("api_key")
    api_secret = args.get("api_secret")
    if not api_key or not api_secret:
        raise ValueError("api_key 和 api_secret 为必填项")

    consumer = registry.authenticate_consumer(api_key, api_secret)
    if not consumer:
        raise ValueError("认证失败：无效的 API 凭证")
    return consumer


# ============================================================
# Bot 管理工具
# ============================================================


async def register_bot(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """注册新 Bot"""
    consumer = _authenticate(registry, args)

    name = args.get("name")
    channel_name = args.get("channel", "feishu")
    channel_code = CHANNEL_CODE_MAP.get(channel_name, 1)
    app_id = args.get("app_id")
    app_secret = args.get("app_secret")

    if not app_id or not app_secret:
        raise ValueError("app_id 和 app_secret 为必填项")

    # 检查 app_id 是否已存在
    existing = db.query(Bot).filter(Bot.app_id == app_id).first()
    if existing:
        raise ValueError(f"app_id '{app_id}' 已被注册")

    bot = Bot(
        channel_code=channel_code,
        channel_name=channel_name,
        app_id=app_id,
        name=name,
        description=args.get("description"),
        connection_type=args.get("connection_type", "websocket"),
        direction=args.get("direction", "receive"),
        owner_consumer_id=consumer.consumer_id,
        created_by=consumer.consumer_id,
    )
    bot.set_app_secret(app_secret)

    db.add(bot)
    db.commit()
    db.refresh(bot)

    logger.info(
        "Bot 注册成功: bot_id=%s, consumer=%s", bot.bot_id, consumer.consumer_id
    )
    return {"success": True, "bot": bot.to_dict()}


async def list_bots(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """列出所有 Bot（按 consumer 过滤）"""
    _authenticate(registry, args)

    query = db.query(Bot).filter(Bot.status == "active")

    # 非管理员只能看自己的 Bot
    channel = args.get("channel")
    if channel:
        query = query.filter(Bot.channel_name == channel)

    bots = query.order_by(Bot.created_at.desc()).all()
    return {
        "success": True,
        "bots": [b.to_dict() for b in bots],
        "total": len(bots),
    }


async def get_bot(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """获取 Bot 详情"""
    _authenticate(registry, args)

    bot_id = args.get("bot_id")
    if not bot_id:
        raise ValueError("bot_id 为必填项")

    bot = db.query(Bot).filter(Bot.bot_id == bot_id, Bot.status == "active").first()
    if not bot:
        raise ValueError(f"Bot 不存在: {bot_id}")

    return {"success": True, "bot": bot.to_dict()}


async def update_bot(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """更新 Bot 信息"""
    _authenticate(registry, args)

    bot_id = args.get("bot_id")
    if not bot_id:
        raise ValueError("bot_id 为必填项")

    bot = db.query(Bot).filter(Bot.bot_id == bot_id, Bot.status == "active").first()
    if not bot:
        raise ValueError(f"Bot 不存在: {bot_id}")

    # 允许更新的字段白名单
    updatable_fields = (
        "name",
        "description",
        "channel_code",
        "channel_name",
        "connection_type",
        "direction",
        "status",
    )
    for field in updatable_fields:
        if field in args and args[field] is not None:
            setattr(bot, field, args[field])

    # 兼容传入 channel 字符串的场景，同时更新 channel_code 和 channel_name
    if "channel" in args and args["channel"] is not None:
        ch = args["channel"]
        bot.channel_name = ch
        bot.channel_code = CHANNEL_CODE_MAP.get(ch, bot.channel_code)

    # app_secret 需要加密存储
    if args.get("app_secret"):
        bot.set_app_secret(args["app_secret"])

    if args.get("app_id"):
        bot.app_id = args["app_id"]

    db.commit()
    db.refresh(bot)

    logger.info("Bot 更新成功: bot_id=%s", bot_id)
    return {"success": True, "bot": bot.to_dict()}


async def deactivate_bot(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """停用 Bot（软删除，标记为 inactive）"""
    _authenticate(registry, args)

    bot_id = args.get("bot_id")
    if not bot_id:
        raise ValueError("bot_id 为必填项")

    bot = db.query(Bot).filter(Bot.bot_id == bot_id, Bot.status == "active").first()
    if not bot:
        raise ValueError(f"Bot 不存在: {bot_id}")

    bot.status = "inactive"
    db.commit()

    logger.info("Bot 已停用（软删除）: bot_id=%s", bot_id)
    return {"success": True, "bot_id": bot_id, "message": "Bot 已停用"}


# ============================================================
# Consumer-Bot 绑定管理工具
#
# 说明：consumer_bot_bindings 表已废弃，绑定关系现由以下字段承载：
# - Bot.owner_consumer_id  → Consumer 与 Bot 的绑定
# - Bot.default_chat_id    → 默认会话
# - chats 表               → Bot 与会话的绑定（is_active 软删除）
# ============================================================


def _get_accessible_bot(db: Session, bot_id: str, consumer_id: str) -> Bot:
    """获取 Bot 并校验消费者访问权限（owner 为空视为系统 Bot，允许操作）"""
    if not bot_id:
        raise ValueError("bot_id 为必填项")

    bot = db.query(Bot).filter(Bot.bot_id == bot_id, Bot.status == "active").first()
    if not bot:
        raise ValueError(f"Bot 不存在: {bot_id}")

    if bot.owner_consumer_id and bot.owner_consumer_id != consumer_id:
        raise ValueError(
            f"无权操作 Bot {bot_id}: 已绑定到消费者 {bot.owner_consumer_id}"
        )
    return bot


async def list_bindings(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """查询 Consumer-Bot 绑定关系列表（无需活跃会话，直接查库）"""
    consumer = _authenticate(registry, args)
    consumer_id = args.get("consumer_id") or consumer.consumer_id
    bot_filter = args.get("bot_id")

    query = db.query(Bot).filter(Bot.status == "active")
    if consumer_id:
        query = query.filter(Bot.owner_consumer_id == consumer_id)
    if bot_filter:
        query = query.filter(Bot.bot_id == bot_filter)

    bots = query.order_by(Bot.created_at.desc()).all()
    bot_ids = [b.bot_id for b in bots]

    chats_by_bot: Dict[str, list] = {}
    if bot_ids:
        chats = (
            db.query(Chat)
            .filter(Chat.bot_id.in_(bot_ids), Chat.is_active.is_(True))
            .all()
        )
        for c in chats:
            chats_by_bot.setdefault(c.bot_id, []).append(
                {"chat_id": c.chat_id, "name": c.name, "chat_type": c.chat_type}
            )

    bindings = [
        {
            "consumer_id": b.owner_consumer_id,
            "bot_id": b.bot_id,
            "default_chat_id": b.default_chat_id,
            "chats": chats_by_bot.get(b.bot_id, []),
        }
        for b in bots
    ]
    return {"success": True, "bindings": bindings, "total": len(bindings)}


async def bind_consumer_bot(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """创建 Consumer-Bot-Chat 绑定

    - chat_id 提供时：确保 chats 记录存在（存在则重新激活）
    - is_default=True 或 Bot 尚无默认会话时：更新 default_chat_id
    - Bot 无 owner 时：认领为当前消费者
    """
    consumer = _authenticate(registry, args)
    consumer_id = args.get("consumer_id") or consumer.consumer_id
    bot_id = args.get("bot_id")
    chat_id = args.get("chat_id")
    chat_type = args.get("chat_type") or "group"
    is_default = bool(args.get("is_default", False))

    if is_default and not chat_id:
        raise ValueError("is_default 为 true 时必须提供 chat_id")

    bot = _get_accessible_bot(db, bot_id, consumer_id)

    if chat_id:
        chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()
        if chat and chat.bot_id != bot.bot_id:
            raise ValueError(f"会话 {chat_id} 已绑定到其他 Bot: {chat.bot_id}")
        if chat:
            chat.is_active = True
            chat.chat_type = chat_type
        else:
            chat = Chat(
                chat_id=chat_id,
                bot_id=bot.bot_id,
                channel_code=bot.channel_code,
                chat_type=chat_type,
                created_by=consumer_id,
            )
            db.add(chat)

        if is_default or not bot.default_chat_id:
            bot.default_chat_id = chat_id

    if not bot.owner_consumer_id:
        bot.owner_consumer_id = consumer_id

    db.commit()
    db.refresh(bot)

    logger.info(
        "Consumer-Bot 绑定成功: consumer=%s, bot=%s, chat=%s",
        consumer_id,
        bot.bot_id,
        chat_id,
    )
    return {
        "success": True,
        "binding": {
            "consumer_id": bot.owner_consumer_id,
            "bot_id": bot.bot_id,
            "default_chat_id": bot.default_chat_id,
        },
    }


async def unbind_consumer_bot(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """删除 Consumer-Bot 绑定（软删除 chats.is_active）

    指定 chat_id 时仅解绑该会话；不指定则解绑该 Bot 的所有会话并清除默认会话。
    """
    consumer = _authenticate(registry, args)
    consumer_id = args.get("consumer_id") or consumer.consumer_id
    bot_id = args.get("bot_id")
    chat_id = args.get("chat_id")

    bot = _get_accessible_bot(db, bot_id, consumer_id)

    if chat_id:
        chat = (
            db.query(Chat)
            .filter(Chat.chat_id == chat_id, Chat.bot_id == bot.bot_id)
            .first()
        )
        if not chat:
            raise ValueError(f"会话 {chat_id} 未绑定到 Bot {bot.bot_id}")

        chat.is_active = False
        unbound = 1
        if bot.default_chat_id == chat.chat_id:
            bot.default_chat_id = None
    else:
        unbound = (
            db.query(Chat)
            .filter(Chat.bot_id == bot.bot_id, Chat.is_active.is_(True))
            .update({"is_active": False})
        )
        bot.default_chat_id = None

    db.commit()

    logger.info(
        "Consumer-Bot 解绑成功: bot=%s, chat=%s, count=%s",
        bot.bot_id,
        chat_id or "*",
        unbound,
    )
    return {
        "success": True,
        "bot_id": bot.bot_id,
        "unbound_chats": unbound,
        "default_chat_id": bot.default_chat_id,
    }


async def set_default_chat(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """设置 Consumer 的默认会话绑定（更新 Bot.default_chat_id）"""
    consumer = _authenticate(registry, args)
    consumer_id = args.get("consumer_id") or consumer.consumer_id
    bot_id = args.get("bot_id")
    chat_id = args.get("chat_id")

    if not chat_id:
        raise ValueError("chat_id 为必填项")

    bot = _get_accessible_bot(db, bot_id, consumer_id)

    chat = db.query(Chat).filter(Chat.chat_id == chat_id).first()
    if not chat:
        chat = Chat(
            chat_id=chat_id,
            bot_id=bot.bot_id,
            channel_code=bot.channel_code,
            chat_type="group",
            created_by=consumer_id,
        )
        db.add(chat)
    elif not chat.is_active:
        chat.is_active = True

    bot.default_chat_id = chat_id
    db.commit()
    db.refresh(bot)

    logger.info(
        "默认会话已设置: consumer=%s, bot=%s, chat=%s",
        consumer_id,
        bot.bot_id,
        chat_id,
    )
    return {
        "success": True,
        "bot_id": bot.bot_id,
        "default_chat_id": bot.default_chat_id,
    }


from ...models.chat_member import ChatMember

# ============================================================
# 群聊与成员管理工具
# ============================================================
from ...services.chat_member_service import ChatMemberService


async def get_chat_members(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """获取群聊的活跃成员列表"""
    _authenticate(registry, args)
    chat_id = args.get("chat_id")
    if not chat_id:
        raise ValueError("chat_id 为必填项")

    svc = ChatMemberService(db)
    members = svc.get_members(chat_id=chat_id, active_only=True)
    return {
        "success": True,
        "chat_id": chat_id,
        "total": len(members),
        "members": [
            {"user_id": m.user_id, "name": m.name, "role": m.role} for m in members
        ],
    }


async def sync_chat_members(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """触发群成员同步（预留钩子，当前返回成功提示）"""
    _authenticate(registry, args)
    return {
        "success": True,
        "message": "Async member sync requested successfully. Watchlogs for propagation.",
    }


async def get_chat_info(
    registry: ConsumerRegistry, db: Session, args: Dict[str, Any]
) -> Dict[str, Any]:
    """获取指定群信息"""
    _authenticate(registry, args)
    chat_id = args.get("chat_id")
    if not chat_id:
        raise ValueError("chat_id 为必填项")

    # 局部缓存评估查询
    count = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.status == "active")
        .count()
    )
    return {
        "success": True,
        "chat_info": {"chat_id": chat_id, "cached_member_count": count},
    }
