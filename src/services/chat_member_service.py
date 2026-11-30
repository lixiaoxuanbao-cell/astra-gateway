"""
ChatMemberService — 群成员管理服务

负责通过 API 更新、拉取和维护数据库本地群聊参与者列表。
为消息组装和 `@` 功能提供缓存依据。
"""

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from src.models.chat_member import ChatMember

logger = logging.getLogger(__name__)


class ChatMemberService:
    """群成员管理服务"""

    def __init__(self, db: Session):
        self.db = db

    def sync_members(
        self, bot_id: str, chat_id: str, members_data: List[Dict[str, Any]]
    ) -> None:
        """
        同步群成员列表并计算留存差集。

        :param bot_id: 关联机器人ID
        :param chat_id: 群组ID
        :param members_data: 成员信息列表，例如 [{"user_id": "ou_xxx", "name": "Alice", "role": "member", "tenant_key": "xxx"}]
        """
        if not members_data:
            return

        # 取现有所有成员用来标记离群人员
        existing = {
            m.user_id: m
            for m in self.db.query(ChatMember)
            .filter(ChatMember.chat_id == chat_id)
            .all()
        }

        updated_users = set()
        for m_data in members_data:
            user_id = m_data.get("user_id")
            if not user_id:
                continue

            updated_users.add(user_id)

            if user_id in existing:
                member = existing[user_id]
                member.name = m_data.get("name", member.name)
                member.role = m_data.get("role", member.role)
                member.status = "active"
                if "tenant_key" in m_data:
                    member.tenant_key = m_data["tenant_key"]
            else:
                new_member = ChatMember(
                    chat_id=chat_id,
                    bot_id=bot_id,
                    user_id=user_id,
                    name=m_data.get("name", "Unknown"),
                    role=m_data.get("role", "member"),
                    tenant_key=m_data.get("tenant_key"),
                    status="active",
                )
                self.db.add(new_member)

        # 标记已离开群组的成员
        for user_id, member in existing.items():
            if user_id not in updated_users and member.status == "active":
                member.status = "left"

        self.db.flush()
        logger.info(
            f"ChatMemberService: 成功为群 {chat_id} 全量同步了 {len(members_data)} 位活跃成员。"
        )

    def get_members(self, chat_id: str, active_only: bool = True) -> List[ChatMember]:
        """获取群内的所有成员列表"""
        query = self.db.query(ChatMember).filter(ChatMember.chat_id == chat_id)
        if active_only:
            query = query.filter(ChatMember.status == "active")
        return query.all()

    def find_member_by_id(self, chat_id: str, user_id: str) -> Optional[ChatMember]:
        """通过 user_id 查找成员"""
        return (
            self.db.query(ChatMember)
            .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user_id)
            .first()
        )

    def find_member_by_name(self, chat_id: str, name: str) -> Optional[ChatMember]:
        """通过群内显示名称模糊匹配/精确查找成员（主要给 LLM 注入定位 @ 用户用）"""
        # Exact match first
        member = (
            self.db.query(ChatMember)
            .filter(
                ChatMember.chat_id == chat_id,
                ChatMember.name == name,
                ChatMember.status == "active",
            )
            .first()
        )
        if member:
            return member

        # Fallback to case-insensitive partial match
        return (
            self.db.query(ChatMember)
            .filter(
                ChatMember.chat_id == chat_id,
                ChatMember.name.ilike(f"%{name}%"),
                ChatMember.status == "active",
            )
            .first()
        )
