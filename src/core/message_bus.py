"""
消息总线模块 (PostgreSQL 兼容版)

由于 astra_gateway 目前统一采用 PG，
此模块提供对该数据库的访问接口，用于 RPA 桥接器直接读取。
"""

import json
import logging
from datetime import datetime
from typing import List

from src.core.database import get_db_session
from src.models.received_message import ReceivedMessage as PGMessage

logger = logging.getLogger(__name__)


class MessageAdapter:
    """包装 PG Message 以兼容旧接口"""

    def __init__(self, pg_msg: PGMessage):
        self.message_id = pg_msg.message_id
        self.chat_id = pg_msg.chat_id
        self.message_type = pg_msg.message_type
        # 从 JSON content 中提取字段
        content_dict = pg_msg.content if isinstance(pg_msg.content, dict) else {}
        self.text = content_dict.get("text", "")
        self.requires_tool_mode = content_dict.get("requires_tool_mode", False)
        self.attachment_json = json.dumps(content_dict.get("attachments", []))

        # 处理时间戳
        if isinstance(pg_msg.created_at, str):
            try:
                self.created_at = datetime.fromisoformat(pg_msg.created_at)
            except ValueError:
                self.created_at = datetime.now()
        else:
            self.created_at = pg_msg.created_at or datetime.now()

        self.status = pg_msg.status
        self.metadata_json = pg_msg.raw_content


class MessageBus:
    """消息总线接口 (基于 PG)"""

    def __init__(self):
        pass

    def get_unprocessed(
        self, limit: int = 10, since: datetime = None, bot_names: list = None
    ) -> List[MessageAdapter]:
        """获取未处理的消息"""
        try:
            with get_db_session() as db:
                query = db.query(PGMessage).filter(PGMessage.status == "pending")

                if since:
                    query = query.filter(PGMessage.created_at > since)

                if bot_names:
                    query = query.filter(PGMessage.bot_id.in_(bot_names))

                pg_msgs = query.order_by(PGMessage.created_at.asc()).limit(limit).all()
                return [MessageAdapter(m) for m in pg_msgs]
        except Exception as e:
            logger.error(f"Error fetching unprocessed messages from PG: {e}")
            return []

    def mark_as_processed(self, message_id: str) -> bool:
        """标记消息为已处理"""
        try:
            with get_db_session() as db:
                msg = (
                    db.query(PGMessage)
                    .filter(PGMessage.message_id == message_id)
                    .first()
                )
                if msg:
                    msg.status = "completed"  # 在 RPA 的生命周期里完成即 completed
                    # 这里也可以记录处理时间
                    # msg.processed_at = datetime.now() 当前模型没有此字端
                    db.commit()
                    return True
                return False
        except Exception as e:
            logger.error(f"Error marking message as processed in PG: {e}")
            return False

    def cleanup_old_processed(self, keep_days: int = 30, keep_min: int = 100) -> int:
        """清理旧消息"""
        return 0
