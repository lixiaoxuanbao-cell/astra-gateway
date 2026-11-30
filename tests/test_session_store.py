"""SessionStore 单元测试模块"""

from datetime import datetime
from unittest.mock import MagicMock

import pytest

from src.models.gateway_session import GatewaySession
from src.services.session_store import SessionStore

# ---------------------------------------------------------------------------
#  Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_db():
    """创建 mock 数据库 session，模拟 SQLAlchemy query chain."""
    db = MagicMock()
    return db


@pytest.fixture()
def store(mock_db):
    """创建 SessionStore 实例."""
    return SessionStore(db=mock_db)


def _build_query_chain(mock_db, result=None):
    """构建 mock query chain 并返回最终 mock.

    支持 .filter().first() / .filter().order_by().first() / .filter().all()
    """
    query = MagicMock()
    mock_db.query.return_value = query
    query.filter.return_value = query
    query.order_by.return_value = query
    query.first.return_value = result
    query.all.return_value = result if isinstance(result, list) else []
    return query


# ---------------------------------------------------------------------------
#  create_or_update
# ---------------------------------------------------------------------------


def test_create_or_update_creates_new_session_when_none_exists(store, mock_db):
    """无活跃会话时应创建新 GatewaySession 并 flush."""
    _build_query_chain(mock_db, result=None)

    result = store.create_or_update(
        bot_id="bot_1",
        chat_id="chat_abc",
        channel_code=1,
        chat_type="p2p",
    )

    # 验证 add + flush 被调用
    mock_db.add.assert_called_once()
    assert mock_db.flush.call_count >= 1

    added_session = mock_db.add.call_args[0][0]
    assert isinstance(added_session, GatewaySession)
    assert added_session.bot_id == "bot_1"
    assert added_session.chat_id == "chat_abc"
    assert added_session.channel_code == 1
    assert added_session.chat_type == "p2p"
    assert added_session.status == "active"
    assert added_session.session_id.startswith("gw_sess_")


def test_create_or_update_updates_existing_session(store, mock_db):
    """已有活跃会话时应刷新 last_active_at 并更新字段."""
    frozen_past = datetime(2020, 1, 1, 0, 0, 0)
    existing = GatewaySession(
        session_id="gw_sess_existing",
        bot_id="bot_1",
        chat_id="chat_abc",
        channel_code=1,
        chat_type="p2p",
        status="active",
    )
    # 手动设置一个确定的过去时间，避免 local/utc 时区差异
    existing.last_active_at = frozen_past
    _build_query_chain(mock_db, result=existing)

    result = store.create_or_update(
        bot_id="bot_1",
        chat_id="chat_abc",
        channel_code=2,
        chat_type="group",
        consumer_id="consumer_x",
    )

    assert result is existing
    assert result.channel_code == 2
    assert result.chat_type == "group"
    assert result.consumer_id == "consumer_x"
    # last_active_at 应被刷新到比 frozen_past 更新的时间
    assert result.last_active_at > frozen_past
    mock_db.flush.assert_called()
    # 不应调用 add（更新而非新建）
    mock_db.add.assert_not_called()


def test_create_or_update_skips_consumer_when_none(store, mock_db):
    """consumer_id 为 None 时不应覆盖已有值."""
    existing = GatewaySession(
        session_id="gw_sess_keep",
        bot_id="bot_1",
        chat_id="chat_abc",
        channel_code=1,
        chat_type="p2p",
        consumer_id="original_consumer",
        status="active",
    )
    _build_query_chain(mock_db, result=existing)

    result = store.create_or_update(
        bot_id="bot_1",
        chat_id="chat_abc",
        channel_code=1,
        chat_type="p2p",
        consumer_id=None,
    )

    assert result.consumer_id == "original_consumer"


# ---------------------------------------------------------------------------
#  get_active_session
# ---------------------------------------------------------------------------


def test_get_active_session_returns_session(store, mock_db):
    """有活跃会话时应返回最新的 GatewaySession."""
    expected = GatewaySession(
        session_id="gw_sess_found",
        bot_id="bot_1",
        channel_code=1,
        status="active",
    )
    _build_query_chain(mock_db, result=expected)

    result = store.get_active_session(bot_id="bot_1")

    assert result is expected
    mock_db.query.assert_called_once_with(GatewaySession)


def test_get_active_session_returns_none_when_empty(store, mock_db):
    """无活跃会话时应返回 None."""
    _build_query_chain(mock_db, result=None)

    result = store.get_active_session(bot_id="bot_nonexistent")

    assert result is None


def test_get_active_session_filters_by_consumer_id(store, mock_db):
    """提供 consumer_id 时应额外过滤."""
    query = _build_query_chain(mock_db, result=None)

    store.get_active_session(bot_id="bot_1", consumer_id="consumer_x")

    # filter 应被调用两次：一次 bot_id+status，一次 consumer_id
    assert query.filter.call_count == 2


# ---------------------------------------------------------------------------
#  bind_consumer
# ---------------------------------------------------------------------------


def test_bind_consumer_updates_fields(store, mock_db):
    """绑定消费者时应更新 consumer_id 和 consumer_session_id."""
    session = GatewaySession(
        session_id="gw_sess_bind",
        bot_id="bot_1",
        channel_code=1,
        status="active",
    )
    _build_query_chain(mock_db, result=session)

    store.bind_consumer(
        session_id="gw_sess_bind",
        consumer_id="consumer_new",
        consumer_session_id="cs_123",
    )

    assert session.consumer_id == "consumer_new"
    assert session.consumer_session_id == "cs_123"
    mock_db.flush.assert_called()


def test_bind_consumer_not_found_does_nothing(store, mock_db):
    """会话不存在时 bind_consumer 应静默返回."""
    _build_query_chain(mock_db, result=None)

    store.bind_consumer(
        session_id="gw_sess_ghost",
        consumer_id="consumer_new",
    )

    mock_db.flush.assert_not_called()


# ---------------------------------------------------------------------------
#  mark_idle / mark_closed
# ---------------------------------------------------------------------------


def test_mark_idle_changes_status(store, mock_db):
    """mark_idle 应将状态改为 idle."""
    session = GatewaySession(
        session_id="gw_sess_idle",
        bot_id="bot_1",
        channel_code=1,
        status="active",
    )
    _build_query_chain(mock_db, result=session)

    store.mark_idle("gw_sess_idle")

    assert session.status == "idle"
    mock_db.flush.assert_called()


def test_mark_closed_changes_status(store, mock_db):
    """mark_closed 应将状态改为 closed."""
    session = GatewaySession(
        session_id="gw_sess_close",
        bot_id="bot_1",
        channel_code=1,
        status="active",
    )
    _build_query_chain(mock_db, result=session)

    store.mark_closed("gw_sess_close")

    assert session.status == "closed"
    mock_db.flush.assert_called()


def test_mark_idle_not_found_does_nothing(store, mock_db):
    """会话不存在时 mark_idle 应静默返回."""
    _build_query_chain(mock_db, result=None)

    store.mark_idle("gw_sess_missing")

    mock_db.flush.assert_not_called()


def test_mark_closed_not_found_does_nothing(store, mock_db):
    """会话不存在时 mark_closed 应静默返回."""
    _build_query_chain(mock_db, result=None)

    store.mark_closed("gw_sess_missing")

    mock_db.flush.assert_not_called()


# ---------------------------------------------------------------------------
#  cleanup_expired
# ---------------------------------------------------------------------------


def test_cleanup_expired_marks_stale_sessions(store, mock_db):
    """超过 TTL 的活跃/idle 会话应被标记为 expired."""
    stale_sessions = [
        GatewaySession(
            session_id=f"gw_sess_stale_{i}",
            bot_id="bot_1",
            channel_code=1,
            status="active",
        )
        for i in range(3)
    ]
    query = _build_query_chain(mock_db, result=stale_sessions)

    count = store.cleanup_expired(ttl_minutes=30)

    assert count == 3
    for s in stale_sessions:
        assert s.status == "expired"
    mock_db.flush.assert_called()


def test_cleanup_expired_returns_zero_when_none_stale(store, mock_db):
    """无过期会话时应返回 0 且不 flush."""
    _build_query_chain(mock_db, result=[])

    count = store.cleanup_expired(ttl_minutes=60)

    assert count == 0
    mock_db.flush.assert_not_called()


def test_cleanup_expired_uses_custom_ttl(store, mock_db):
    """应使用自定义 TTL 值计算截止时间."""
    _build_query_chain(mock_db, result=[])

    store.cleanup_expired(ttl_minutes=120)

    # 验证 query 被调用（间接验证 TTL 参数被使用）
    mock_db.query.assert_called_once_with(GatewaySession)
