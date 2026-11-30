"""
ConsumerResolver — 消费者解析服务

1. resolve_consumer_id_or_name()  (TD-05)
   将 consumer name 或 consumer_id 解析为真实 consumer_id。
   供 BotService / BaseRPABridge 等多处调用，避免重复实现。

2. ConsumerResolver.resolve()
   根据 bot_id / session_id 从多个层级确定应将消息发给哪个消费者。
   设计参考：bot_solution_v3_20260324.md §4.4

   三级优先级（由高到低）：
     1. Session 绑定：GatewaySession.consumer_id 非空
     2. Bot.owner_consumer_id（主要来源）
     3. Consumer.is_default = True（兜底）

注意：ConsumerBotBinding 已废弃，使用 Bot.owner_consumer_id 作为主要配置来源
"""

import logging
from typing import Optional

from sqlalchemy.orm import Session

from src.models.bot import Bot
from src.models.consumer import Consumer
from src.models.gateway_session import GatewaySession

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
#  TD-05: 统一 consumer name/id 解析函数
# ------------------------------------------------------------------ #


def resolve_consumer_id_or_name(
    consumer_id_or_name: str,
    db: Session,
) -> str:
    """将 consumer name 解析为真实 consumer_id。

    支持传入 consumer_id（如 claude_4128b6e6）或 name（如 claude_code），
    自动识别并返回真实 consumer_id。

    Args:
        consumer_id_or_name: consumer_id 或 name
        db: SQLAlchemy Session（调用方负责生命周期）

    Returns:
        真实 consumer_id；无法解析时返回原值
    """
    if not consumer_id_or_name:
        return consumer_id_or_name

    # 已是标准格式（cons_ 开头）直接返回
    if consumer_id_or_name.startswith("cons_"):
        return consumer_id_or_name

    # 先按 consumer_id 精确匹配
    exists = (
        db.query(Consumer.consumer_id)
        .filter(Consumer.consumer_id == consumer_id_or_name)
        .first()
    )
    if exists:
        return consumer_id_or_name

    # 按 name 查找
    consumer = (
        db.query(Consumer.consumer_id)
        .filter(Consumer.name == consumer_id_or_name)
        .first()
    )
    if consumer:
        resolved = consumer[0]
        # RPA 轮询链路每个周期都会走到这里，INFO 会刷屏（曾撑爆 56MB 日志），
        # 降为 DEBUG；init 成功解析时 base_rpa 侧仍有一次性 INFO 可查
        logger.debug(
            "consumer name '%s' resolved to consumer_id '%s'",
            consumer_id_or_name,
            resolved,
        )
        return resolved

    # 都找不到，返回原值（后续查询会返回空结果）
    logger.warning(
        "resolve_consumer_id_or_name: no match for '%s' in consumers table",
        consumer_id_or_name,
    )
    return consumer_id_or_name


class ConsumerResolver:
    """消费者解析服务

    所有方法接收外部 db Session，不自管连接生命周期。
    """

    def __init__(self, db: Session):
        self.db = db

    def resolve(
        self,
        bot_id: str,
        session_id: Optional[str] = None,
    ) -> Optional[str]:
        """解析应将消息路由给哪个消费者。

        按三级优先级顺序查找：
          1. Session 直接绑定
          2. Bot.owner_consumer_id（主要来源）
          3. Consumer.is_default = True（兜底）

        在任意一级命中时，若提供了 session_id，则会将 consumer_id 回写到该 session。

        Args:
            bot_id: 机器人 ID
            session_id: 网关会话 session_id（可选，命中时回写）

        Returns:
            consumer_id 字符串，或 None（完全未找到）
        """
        # ---------------------------------------------------------------- #
        #  Level 1：Session 绑定
        # ---------------------------------------------------------------- #
        if session_id:
            gw_session = (
                self.db.query(GatewaySession)
                .filter(GatewaySession.session_id == session_id)
                .first()
            )
            if gw_session and gw_session.consumer_id:
                logger.info(
                    f"ConsumerResolver: L1 session_binding hit — "
                    f"consumer_id={gw_session.consumer_id} for bot={bot_id} session={session_id}"
                )
                return gw_session.consumer_id

        # ---------------------------------------------------------------- #
        #  Level 2：Bot.owner_consumer_id（主要配置来源）
        # ---------------------------------------------------------------- #
        bot = self.db.query(Bot).filter(Bot.bot_id == bot_id).first()
        if bot and getattr(bot, "owner_consumer_id", None):
            logger.info(
                f"ConsumerResolver: L2 owner_consumer_id hit — "
                f"consumer_id={bot.owner_consumer_id} for bot={bot_id}"
            )
            self._write_back_session(session_id, bot.owner_consumer_id)
            return bot.owner_consumer_id

        # ---------------------------------------------------------------- #
        #  Level 3：Consumer.is_default = True（兜底）
        # ---------------------------------------------------------------- #
        default_consumer = (
            self.db.query(Consumer)
            .filter(
                Consumer.is_default.is_(True),
                Consumer.status == "active",
            )
            .first()
        )
        if default_consumer:
            logger.info(
                f"ConsumerResolver: L3 is_default hit — "
                f"consumer_id={default_consumer.consumer_id}"
            )
            self._write_back_session(session_id, default_consumer.consumer_id)
            return default_consumer.consumer_id

        logger.warning(
            f"ConsumerResolver: all 3 levels exhausted for bot={bot_id} session={session_id}, "
            f"returning None"
        )
        return None

    # ------------------------------------------------------------------ #
    #  内部工具
    # ------------------------------------------------------------------ #

    def _write_back_session(self, session_id: Optional[str], consumer_id: str) -> None:
        """若提供了 session_id，将解析到的 consumer_id 回写到数据库。"""
        if not session_id:
            return
        try:
            gw_session = (
                self.db.query(GatewaySession)
                .filter(GatewaySession.session_id == session_id)
                .first()
            )
            if gw_session and not gw_session.consumer_id:
                gw_session.consumer_id = consumer_id
                self.db.flush()
                logger.debug(
                    f"ConsumerResolver: wrote back consumer_id={consumer_id} "
                    f"to session={session_id}"
                )
        except Exception as e:
            logger.error(f"ConsumerResolver._write_back_session failed: {e}")
