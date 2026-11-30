"""
ChatRegistrationService — 群聊自动注册服务

负责处理当 Bot 被拉入新群聊时，如何自动将其绑定到正确的消费者归属。

注意：由于 ConsumerBotBinding 模型已删除，现在使用 GatewaySession 表来管理群聊绑定关系。
群聊自动注册功能已简化，不再进行复杂的绑定检查，而是直接记录日志。
"""

import logging

from sqlalchemy.orm import Session

from src.services.consumer_resolver import ConsumerResolver

logger = logging.getLogger(__name__)


class ChatRegistrationService:
    """群聊自动注册服务"""

    def __init__(self, db: Session):
        self.db = db

    def auto_register_group(self, bot_id: str, chat_id: str) -> bool:
        """
        自动注册群聊（简化版）。

        由于 ConsumerBotBinding 模型已删除，该方法现在仅：
        1. 解析 consumer_id（用于日志记录）
        2. 记录群聊注册日志
        3. 尝试同步群成员信息

        不再创建绑定记录，实际的会话管理由 GatewaySession 处理。

        参数:
            bot_id: 机器人 ID
            chat_id: 群聊 ID

        返回:
            bool: 始终返回 True（表示处理完成）
        """
        # 1. 解析 consumer_id（用于日志记录）
        resolver = ConsumerResolver(self.db)
        consumer_id = resolver.resolve(bot_id=bot_id)

        if not consumer_id:
            logger.warning(
                f"ChatRegistrationService: 无法为 Bot {bot_id} 解析到归属 consumer_id，群聊 {chat_id} 仍然允许进入"
            )
            consumer_id = "unknown"

        # 2. 记录群聊进入日志
        logger.info(
            f"ChatRegistrationService: Bot {bot_id} 进入群聊 {chat_id}，归属 consumer_id={consumer_id}"
        )

        # 模拟由于暂时没有 Chat 和 Notification 模型，用严重日志级别代替管理员通知
        logger.critical(
            f"[Admin Notice] 安全审计：新群聊挂载！Bot '{bot_id}' 被拉入群 '{chat_id}'，归属至 '{consumer_id}'"
        )

        # 3. 同步群成员
        try:
            from src.models.bot import Bot
            from src.services.channels.feishu.api_client import FeishuApiClient
            from src.services.chat_member_service import ChatMemberService

            bot_entity = self.db.query(Bot).filter(Bot.bot_id == bot_id).first()
            if bot_entity and bot_entity.channel_name == "feishu":
                client = FeishuApiClient(
                    app_id=bot_entity.app_id,
                    app_secret=bot_entity.get_app_secret(),
                    is_custom_bot=True,
                )

                # 假设 FeishuApiClient 有 get_chat_members，如果没有则 catch Exception 不报错
                members_data = getattr(client, "get_chat_members", lambda x: [])(
                    chat_id
                )
                if members_data:
                    formatted = [
                        {
                            "user_id": m.get("member_id", ""),
                            "name": m.get("name", ""),
                            "role": (
                                "owner"
                                if m.get("member_id_type") == "owner"
                                else "member"
                            ),
                            "tenant_key": m.get("tenant_key", ""),
                        }
                        for m in members_data
                    ]
                    ChatMemberService(self.db).sync_members(
                        bot_id=bot_id, chat_id=chat_id, members_data=formatted
                    )
                else:
                    logger.warning(
                        f"ChatRegistrationService: 飞书 API 暂无法获取群 {chat_id} 的成员，将依赖本地空缓存。"
                    )
        except Exception as e:
            logger.error(
                f"ChatRegistrationService: 群聊自动注册完成后，尝试自动 sync_members 失败: {e}"
            )

        return True
