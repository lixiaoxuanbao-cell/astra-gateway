"""
Tests for Consumer-Bot binding MCP tools (bot_tools.py)

覆盖 list_bindings / bind_consumer_bot / unbind_consumer_bot / set_default_chat。
绑定语义（consumer_bot_bindings 表已废弃）：
- Bot.owner_consumer_id → Consumer 绑定
- Bot.default_chat_id   → 默认会话
- chats.is_active       → 会话绑定（软删除）
"""

import asyncio
import uuid
from unittest.mock import Mock

import pytest

from src.core.registry import ConsumerRegistry
from src.mcp.tools import bot_tools
from src.models.bot import Bot, Chat

AUTH = {"api_key": "test-key", "api_secret": "test-secret"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def registry():
    """Mock registry，认证始终返回 test consumer"""
    reg = Mock(spec=ConsumerRegistry)
    consumer = Mock()
    consumer.consumer_id = "consumer-test-1"
    reg.authenticate_consumer = Mock(return_value=consumer)
    return reg


def make_bot(db, owner="consumer-test-1", default_chat=None) -> Bot:
    bot = Bot(
        bot_id=f"bot_{uuid.uuid4().hex[:12]}",
        name="Test Bot",
        app_id=f"app_{uuid.uuid4().hex[:8]}",
        channel_code=1,
        channel_name="feishu",
        owner_consumer_id=owner,
        default_chat_id=default_chat,
    )
    db.add(bot)
    db.commit()
    db.refresh(bot)
    return bot


def make_chat(db, bot_id, active=True) -> Chat:
    chat = Chat(
        chat_id=f"oc_{uuid.uuid4().hex[:12]}",
        bot_id=bot_id,
        channel_code=1,
        chat_type="group",
        is_active=active,
    )
    db.add(chat)
    db.commit()
    db.refresh(chat)
    return chat


# ============================================================
# list_bindings
# ============================================================


class TestListBindings:
    def test_returns_only_owned_bots_with_chats(self, db_session, registry):
        bot = make_bot(db_session, owner="consumer-test-1")
        other = make_bot(db_session, owner="consumer-other")
        chat = make_chat(db_session, bot.bot_id)
        make_chat(db_session, bot.bot_id, active=False)  # 已解绑，不应返回

        result = run(
            bot_tools.list_bindings(
                registry, db_session, {**AUTH, "consumer_id": "consumer-test-1"}
            )
        )

        assert result["success"] is True
        assert result["total"] == 1
        binding = result["bindings"][0]
        assert binding["bot_id"] == bot.bot_id
        assert binding["consumer_id"] == "consumer-test-1"
        assert [c["chat_id"] for c in binding["chats"]] == [chat.chat_id]
        assert other.bot_id not in [b["bot_id"] for b in result["bindings"]]

    def test_filters_by_bot_id(self, db_session, registry):
        bot_a = make_bot(db_session)
        make_bot(db_session)

        result = run(
            bot_tools.list_bindings(
                registry,
                db_session,
                {
                    **AUTH,
                    "consumer_id": "consumer-test-1",
                    "bot_id": bot_a.bot_id,
                },
            )
        )

        assert result["total"] == 1
        assert result["bindings"][0]["bot_id"] == bot_a.bot_id

    def test_empty_when_no_owned_bots(self, db_session, registry):
        result = run(
            bot_tools.list_bindings(
                registry, db_session, {**AUTH, "consumer_id": "nobody"}
            )
        )
        assert result["success"] is True
        assert result["bindings"] == []
        assert result["total"] == 0

    def test_missing_credentials_raises(self, db_session, registry):
        registry.authenticate_consumer = Mock(return_value=None)
        with pytest.raises(ValueError, match="认证失败"):
            run(bot_tools.list_bindings(registry, db_session, AUTH))


# ============================================================
# bind_consumer_bot
# ============================================================


class TestBindConsumerBot:
    def test_creates_chat_and_sets_default(self, db_session, registry):
        bot = make_bot(db_session, owner=None)
        chat_id = f"oc_{uuid.uuid4().hex[:12]}"

        result = run(
            bot_tools.bind_consumer_bot(
                registry,
                db_session,
                {
                    **AUTH,
                    "bot_id": bot.bot_id,
                    "chat_id": chat_id,
                    "chat_type": "p2p",
                    "is_default": True,
                },
            )
        )

        assert result["success"] is True
        db_session.expire_all()
        updated = db_session.query(Bot).filter_by(bot_id=bot.bot_id).first()
        assert updated.owner_consumer_id == "consumer-test-1"
        assert updated.default_chat_id == chat_id
        chat = db_session.query(Chat).filter_by(chat_id=chat_id).one()
        assert chat.bot_id == bot.bot_id
        assert chat.chat_type == "p2p"
        assert chat.is_active is True

    def test_reactivates_existing_chat_without_default(self, db_session, registry):
        bot = make_bot(db_session, default_chat="oc_keep")
        chat = make_chat(db_session, bot.bot_id, active=False)

        result = run(
            bot_tools.bind_consumer_bot(
                registry,
                db_session,
                {**AUTH, "bot_id": bot.bot_id, "chat_id": chat.chat_id},
            )
        )

        assert result["success"] is True
        db_session.expire_all()
        updated = db_session.query(Bot).filter_by(bot_id=bot.bot_id).first()
        # 已有默认会话且未要求 is_default → 不覆盖
        assert updated.default_chat_id == "oc_keep"
        assert (
            db_session.query(Chat).filter_by(chat_id=chat.chat_id).one().is_active
            is True
        )

    def test_is_default_without_chat_raises(self, db_session, registry):
        bot = make_bot(db_session)
        with pytest.raises(ValueError, match="chat_id"):
            run(
                bot_tools.bind_consumer_bot(
                    registry,
                    db_session,
                    {**AUTH, "bot_id": bot.bot_id, "is_default": True},
                )
            )

    def test_denied_when_owned_by_other_consumer(self, db_session, registry):
        bot = make_bot(db_session, owner="consumer-other")
        with pytest.raises(ValueError, match="无权操作"):
            run(
                bot_tools.bind_consumer_bot(
                    registry,
                    db_session,
                    {**AUTH, "bot_id": bot.bot_id, "chat_id": "oc_x"},
                )
            )

    def test_chat_bound_to_other_bot_raises(self, db_session, registry):
        bot = make_bot(db_session)
        other_bot = make_bot(db_session)
        chat = make_chat(db_session, other_bot.bot_id)

        with pytest.raises(ValueError, match="已绑定到其他 Bot"):
            run(
                bot_tools.bind_consumer_bot(
                    registry,
                    db_session,
                    {**AUTH, "bot_id": bot.bot_id, "chat_id": chat.chat_id},
                )
            )


# ============================================================
# unbind_consumer_bot
# ============================================================


class TestUnbindConsumerBot:
    def test_unbind_single_chat_clears_default(self, db_session, registry):
        bot = make_bot(db_session)
        chat = make_chat(db_session, bot.bot_id)
        keep = make_chat(db_session, bot.bot_id)
        bot.default_chat_id = chat.chat_id
        db_session.commit()

        result = run(
            bot_tools.unbind_consumer_bot(
                registry,
                db_session,
                {**AUTH, "bot_id": bot.bot_id, "chat_id": chat.chat_id},
            )
        )

        assert result["success"] is True
        assert result["unbound_chats"] == 1
        assert result["default_chat_id"] is None
        db_session.expire_all()
        assert (
            db_session.query(Chat).filter_by(chat_id=chat.chat_id).one().is_active
            is False
        )
        assert (
            db_session.query(Chat).filter_by(chat_id=keep.chat_id).one().is_active
            is True
        )

    def test_unbind_all_chats(self, db_session, registry):
        bot = make_bot(db_session, default_chat="oc_default")
        make_chat(db_session, bot.bot_id)
        make_chat(db_session, bot.bot_id)

        result = run(
            bot_tools.unbind_consumer_bot(
                registry, db_session, {**AUTH, "bot_id": bot.bot_id}
            )
        )

        assert result["success"] is True
        assert result["unbound_chats"] == 2
        assert result["default_chat_id"] is None
        db_session.expire_all()
        active = (
            db_session.query(Chat)
            .filter(Chat.bot_id == bot.bot_id, Chat.is_active.is_(True))
            .count()
        )
        assert active == 0

    def test_unbind_unknown_chat_raises(self, db_session, registry):
        bot = make_bot(db_session)
        with pytest.raises(ValueError, match="未绑定"):
            run(
                bot_tools.unbind_consumer_bot(
                    registry,
                    db_session,
                    {**AUTH, "bot_id": bot.bot_id, "chat_id": "oc_missing"},
                )
            )


# ============================================================
# set_default_chat
# ============================================================


class TestSetDefaultChat:
    def test_sets_default_and_creates_chat(self, db_session, registry):
        bot = make_bot(db_session)
        chat_id = f"oc_{uuid.uuid4().hex[:12]}"

        result = run(
            bot_tools.set_default_chat(
                registry,
                db_session,
                {**AUTH, "bot_id": bot.bot_id, "chat_id": chat_id},
            )
        )

        assert result["success"] is True
        assert result["default_chat_id"] == chat_id
        assert db_session.query(Chat).filter_by(chat_id=chat_id).one().is_active is True

    def test_reactivates_existing_chat(self, db_session, registry):
        bot = make_bot(db_session)
        chat = make_chat(db_session, bot.bot_id, active=False)

        result = run(
            bot_tools.set_default_chat(
                registry,
                db_session,
                {**AUTH, "bot_id": bot.bot_id, "chat_id": chat.chat_id},
            )
        )

        assert result["success"] is True
        db_session.expire_all()
        assert (
            db_session.query(Chat).filter_by(chat_id=chat.chat_id).one().is_active
            is True
        )

    def test_missing_chat_id_raises(self, db_session, registry):
        bot = make_bot(db_session)
        with pytest.raises(ValueError, match="chat_id 为必填项"):
            run(
                bot_tools.set_default_chat(
                    registry, db_session, {**AUTH, "bot_id": bot.bot_id}
                )
            )
