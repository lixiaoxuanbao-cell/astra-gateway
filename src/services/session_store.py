"""
SessionStore — 网关会话存储服务

管理 GatewaySession 的完整生命周期：创建、更新、绑定消费者、关闭、过期清理。
设计参考：bot_solution_v3_20260324.md §4.2
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from src.models.gateway_session import GatewaySession

logger = logging.getLogger(__name__)


class SessionStore:
    """网关会话存储服务

    依赖：GatewaySession ORM 模型（需要 gateway_sessions 表已存在）
    所有方法均接收外部传入的 db: Session，不自管连接生命周期。
    """

    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------ #
    #  创建 / 更新
    # ------------------------------------------------------------------ #

    def create_or_update(
        self,
        bot_id: str,
        chat_id: str,
        channel_code: int,
        chat_type: str,
        consumer_id: Optional[str] = None,
    ) -> GatewaySession:
        """创建或更新网关会话。

        以 (bot_id, chat_id) 为唯一键查找已有活跃会话，若存在则刷新
        last_active_at；若没有则创建新会话。

        Args:
            bot_id: 机器人 ID
            chat_id: 聊天窗口 ID
            channel_code: 渠道编码（如飞书 = 1）
            chat_type: 会话类型，"p2p" 或 "group"（必须从报文中提取）
            consumer_id: 消费者 ID（可选，用于会话绑定）

        Returns:
            最新的 GatewaySession 实例（已 flush 到数据库但未 commit）
        """
        session = (
            self.db.query(GatewaySession)
            .filter(
                GatewaySession.bot_id == bot_id,
                GatewaySession.chat_id == chat_id,
                GatewaySession.status == "active",
            )
            .first()
        )

        if session:
            session.last_active_at = datetime.utcnow()
            session.channel_code = channel_code
            session.chat_type = chat_type
            if consumer_id:
                session.consumer_id = consumer_id
            self.db.flush()
            logger.debug(
                f"SessionStore: updated session {session.session_id} for bot={bot_id} chat={chat_id}"
            )
        else:
            session_id = f"gw_sess_{uuid.uuid4().hex}"
            session = GatewaySession(
                session_id=session_id,
                bot_id=bot_id,
                channel_code=channel_code,
                chat_id=chat_id,
                chat_type=chat_type,
                consumer_id=consumer_id,
                status="active",
            )
            self.db.add(session)
            self.db.flush()
            logger.info(
                f"SessionStore: created session {session_id} for bot={bot_id} chat={chat_id} consumer={consumer_id}"
            )

        return session

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #

    def get_active_session(
        self,
        bot_id: str,
        consumer_id: Optional[str] = None,
    ) -> Optional[GatewaySession]:
        """查询指定 bot 的活跃会话。

        如果提供了 consumer_id，则额外过滤消费者绑定。

        Returns:
            最新活跃的 GatewaySession，或 None
        """
        query = self.db.query(GatewaySession).filter(
            GatewaySession.bot_id == bot_id,
            GatewaySession.status == "active",
        )

        if consumer_id:
            query = query.filter(GatewaySession.consumer_id == consumer_id)

        session = query.order_by(GatewaySession.last_active_at.desc()).first()

        if session:
            logger.debug(
                f"SessionStore: found active session {session.session_id} "
                f"for bot={bot_id} consumer={consumer_id}"
            )
        else:
            logger.debug(
                f"SessionStore: no active session for bot={bot_id} consumer={consumer_id}"
            )

        return session

    # ------------------------------------------------------------------ #
    #  绑定消费者
    # ------------------------------------------------------------------ #

    def bind_consumer(
        self,
        session_id: str,
        consumer_id: str,
        consumer_session_id: Optional[str] = None,
    ) -> None:
        """将消费者绑定到会话。

        Args:
            session_id: 网关会话 ID（session_id 字段，非 id 主键）
            consumer_id: 消费者 ID
            consumer_session_id: 消费者侧的会话标识（可选）
        """
        session = (
            self.db.query(GatewaySession)
            .filter(GatewaySession.session_id == session_id)
            .first()
        )

        if not session:
            logger.warning(
                f"SessionStore.bind_consumer: session {session_id} not found"
            )
            return

        session.consumer_id = consumer_id
        if consumer_session_id is not None:
            session.consumer_session_id = consumer_session_id

        self.db.flush()
        logger.info(
            f"SessionStore: bound consumer {consumer_id} to session {session_id}"
        )

    # ------------------------------------------------------------------ #
    #  状态变更
    # ------------------------------------------------------------------ #

    def mark_idle(self, session_id: str) -> None:
        """将会话状态改为 idle（仍可继续激活）。"""
        session = (
            self.db.query(GatewaySession)
            .filter(GatewaySession.session_id == session_id)
            .first()
        )
        if not session:
            logger.warning(f"SessionStore.mark_idle: session {session_id} not found")
            return

        session.status = "idle"
        self.db.flush()
        logger.debug(f"SessionStore: session {session_id} -> idle")

    def mark_closed(self, session_id: str) -> None:
        """将会话状态改为 closed（终态）。"""
        session = (
            self.db.query(GatewaySession)
            .filter(GatewaySession.session_id == session_id)
            .first()
        )
        if not session:
            logger.warning(f"SessionStore.mark_closed: session {session_id} not found")
            return

        session.status = "closed"
        self.db.flush()
        logger.info(f"SessionStore: session {session_id} -> closed")

    # ------------------------------------------------------------------ #
    #  过期清理
    # ------------------------------------------------------------------ #

    def cleanup_expired(self, ttl_minutes: int = 60) -> int:
        """将超过 TTL 的活跃会话标记为 expired。

        Args:
            ttl_minutes: 过期阈值（分钟），默认 60

        Returns:
            本次标记为 expired 的会话数量
        """
        cutoff = datetime.utcnow() - timedelta(minutes=ttl_minutes)

        sessions = (
            self.db.query(GatewaySession)
            .filter(
                GatewaySession.status.in_(["active", "idle"]),
                GatewaySession.last_active_at < cutoff,
            )
            .all()
        )

        count = len(sessions)
        for s in sessions:
            s.status = "expired"

        if count:
            self.db.flush()
            logger.info(
                f"SessionStore: expired {count} inactive sessions (ttl={ttl_minutes}m)"
            )

        return count
