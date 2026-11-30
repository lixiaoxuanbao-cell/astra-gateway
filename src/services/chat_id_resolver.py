"""
ChatIdResolver — 出站路由器
控制层负责决定最终消息要发往哪个群聊/私聊。
包含4级降级策略，确保消息不发错位置（宁缺毋滥，安全优先）。

注意：ConsumerBotBinding 已废弃，L4 降级策略已移除
"""

import logging
from typing import Optional

from sqlalchemy.orm import Session

from src.models.gateway_session import GatewaySession
from src.models.received_message import ReceivedMessage

logger = logging.getLogger(__name__)


class ChatIdResolver:
    """ChatId 解析器服务（出站路由）"""

    def __init__(self, db: Session):
        self.db = db

    def resolve_chat_id(
        self,
        bot_id: str,
        chat_id: Optional[str] = None,
        session_id: Optional[str] = None,
        consumer_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        parent_id: Optional[str] = None,
    ) -> Optional[str]:
        """
        解析路由的目标 chat_id (4级优先级)
        """
        # 1. 显式 chat_id
        if chat_id and chat_id.strip() and chat_id.strip().lower() != "default":
            logger.info(f"ChatIdResolver: L1 explicit chat_id hit -> {chat_id}")
            return chat_id.strip()

        # 2. session 绑定
        if session_id:
            gw_session = (
                self.db.query(GatewaySession)
                .filter(GatewaySession.session_id == session_id)
                .first()
            )
            if (
                gw_session
                and gw_session.chat_id
                and gw_session.chat_id.lower() != "default"
            ):
                logger.info(
                    f"ChatIdResolver: L2 session dict hit -> {gw_session.chat_id}"
                )
                return gw_session.chat_id

        # 3. thread_id / parent_id 反查 (通过 ReceivedMessage 表)
        msg_id_to_lookup = parent_id or thread_id
        if msg_id_to_lookup:
            msg = (
                self.db.query(ReceivedMessage)
                .filter(ReceivedMessage.message_id == msg_id_to_lookup)
                .first()
            )
            if msg and msg.chat_id and msg.chat_id.lower() != "default":
                logger.info(
                    f"ChatIdResolver: L3 thread_id/parent_id hit -> {msg.chat_id} (from msg {msg_id_to_lookup})"
                )
                return msg.chat_id

        # 4. 毫无路由（静默跳过策略的前置体现）
        logger.warning(
            f"ChatIdResolver: L4 no logic matched, returning None (bot_id={bot_id}, session_id={session_id})"
        )
        return None
