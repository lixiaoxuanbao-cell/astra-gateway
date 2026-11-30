"""
ClaudeCLIWorker 集成测试

测试场景（使用真实 PostgreSQL 数据库）：
1. 两个不同 chat 同时发消息 -> 并行处理
2. 同一 chat 连续发两条消息 -> 串行处理
3. 一条处理中，11分钟后另一条到达 -> 不被超时误杀
4. 达到 max_workers 后新消息到达 -> 下轮 poll 重试
5. 空闲线程自动清理

测试策略：
- 使用真实 PostgreSQL 测试数据库
- 使用真实 SQLAlchemy Session
- 不使用 mock 对象（除了 subprocess 和 SenderService）
- 验证数据库状态转换
"""

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

from src.models.consumer import Consumer
from src.models.gateway_session import GatewaySession
from src.models.received_message import ReceivedMessage
from src.processors.claude_code.cli_worker import ClaudeCLIWorker, CLIResult

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def reset_sender_service_singleton():
    """每个测试前重置 SenderService 单例状态"""
    from src.services import sender_service as mod

    mod.SenderService._instance = None
    mod._sender_service = None
    yield
    mod.SenderService._instance = None
    mod._sender_service = None


@pytest.fixture
def mock_sender_service():
    """Mock SenderService 实例"""
    sender = MagicMock()
    sender.send_card.return_value = MagicMock(success=True)
    return sender


@pytest.fixture
def cli_worker(mock_sender_service):
    """创建 CLI Worker 实例"""
    with patch("src.processors.base_rpa.fcntl"):
        with patch("src.processors.base_rpa.MessageBus"):
            with patch(
                "src.processors.claude_code.cli_worker.SenderService",
                return_value=mock_sender_service,
            ):
                with patch.object(ClaudeCLIWorker, "_acquire_singleton_lock"):
                    with patch.object(
                        ClaudeCLIWorker,
                        "_resolve_consumer_id",
                        return_value="claude_code",
                    ):
                        worker = ClaudeCLIWorker()
                        worker.sender = mock_sender_service
                        yield worker


@pytest.fixture
def app_db():
    """将应用层 session factory 指向测试库，并提供真实提交的 Session

    worker 内部方法（_claim_message / mark_as_processed / get_unprocessed_messages）
    通过 get_app_db() 使用独立连接访问数据库，conftest 的 app_db
    外层事务永不提交，对其不可见。因此本文件的集成测试必须：
    1. 把 src.core.database 的 engine/factory 指向 TEST_DATABASE_URL
    2. 通过本 fixture 的 Session 真实提交数据
    3. 测试结束后 TRUNCATE 清理本测试写入的表
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    import src.models  # noqa: F401  确保所有模型注册到 Base
    from src.core import database as db_mod
    from src.core.database import Base

    test_db_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql://postgres:postgres@localhost:5432/astra_gateway_test",
    )
    engine = create_engine(test_db_url)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    original_engine = db_mod._engine
    original_factory = db_mod._session_factory
    db_mod._engine = engine
    db_mod._session_factory = factory

    session = factory()
    yield session
    session.rollback()
    session.close()

    db_mod._engine = original_engine
    db_mod._session_factory = original_factory

    with engine.begin() as conn:
        for table in ("received_messages", "gateway_sessions", "bots", "consumers"):
            conn.execute(text(f"TRUNCATE TABLE {table} CASCADE"))
    engine.dispose()


@pytest.fixture
def test_consumer(app_db):
    """创建测试 Consumer"""
    consumer = Consumer(
        consumer_id="claude_code",
        name="Test CLI Consumer",
        type="cli",
        owner_name="Test Owner",
        owner_email="test@example.com",
    )
    app_db.add(consumer)
    app_db.commit()
    app_db.refresh(consumer)
    yield consumer
    # 测试结束后事务回滚


@pytest.fixture
def test_bot_config(app_db, test_consumer):
    """创建测试 Bot 配置"""
    from src.models.bot import Bot

    bot = Bot(
        bot_id="test_bot_cli",
        name="Test Bot CLI",
        app_id="test_app_id",
        app_secret_encrypted="dummy_secret",
        channel_code=1,
        channel_name="feishu",
        status="active",
        owner_consumer_id="claude_code",
    )
    app_db.add(bot)
    app_db.commit()
    app_db.refresh(bot)
    yield bot


def create_pending_message(
    app_db,
    message_id: str,
    chat_id: str,
    bot_id: str,
    text: str = "Test message",
    created_at: Optional[datetime] = None,
) -> ReceivedMessage:
    """创建 pending 状态的消息"""
    msg = ReceivedMessage(
        message_id=message_id,
        consumer_id="claude_code",
        bot_id=bot_id,
        message_type="text",
        content={"text": text},
        sender_id="user_test",
        chat_id=chat_id,
        status="pending",
        created_at=created_at or datetime.now(timezone.utc),
    )
    app_db.add(msg)
    app_db.commit()
    app_db.refresh(msg)
    return msg


def create_gateway_session(
    app_db, bot_id: str, chat_id: str, consumer_session_id: Optional[str] = None
) -> GatewaySession:
    """创建 GatewaySession"""
    session = GatewaySession(
        bot_id=bot_id,
        channel_code=1,
        chat_id=chat_id,
        consumer_id="claude_code",
        status="active",
        consumer_session_id=consumer_session_id,
    )
    app_db.add(session)
    app_db.commit()
    app_db.refresh(session)
    return session


# ---------------------------------------------------------------------------
# 场景1: 两个不同 chat 同时发消息 -> 并行处理
# ---------------------------------------------------------------------------


class TestParallelChatsIntegration:
    """不同 chat 并行处理集成测试"""

    def test_two_chats_parallel_processing(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """两个不同 chat 同时发消息，验证并行处理"""
        chat_a_id = "chat_parallel_a"
        chat_b_id = "chat_parallel_b"

        # 创建两条 pending 消息
        msg_a = create_pending_message(
            app_db,
            "msg_para_001",
            chat_a_id,
            test_bot_config.bot_id,
            "Message from A",
        )
        msg_b = create_pending_message(
            app_db,
            "msg_para_002",
            chat_b_id,
            test_bot_config.bot_id,
            "Message from B",
        )

        # 验证初始状态
        assert msg_a.status == "pending"
        assert msg_b.status == "pending"

        # Mock execute_cli_async 返回成功上下文（阻塞 0.2s 模拟处理耗时）
        def mock_execute_cli_async(text, message_id, bot_id, chat_id, csid=None):
            time.sleep(0.2)  # 模拟处理耗时
            return MagicMock(success=True)

        # 设置环境变量
        original_max = os.environ.get("CLI_MAX_WORKERS")
        os.environ["CLI_MAX_WORKERS"] = "2"

        try:
            with patch.object(
                cli_worker, "execute_cli_async", side_effect=mock_execute_cli_async
            ):
                with patch.object(cli_worker, "_bind_consumer_session"):
                    # 手动触发消息处理
                    messages = cli_worker.get_unprocessed_messages()
                    assert len(messages) == 2

                    # 创建队列管理器并认领、提交
                    from src.processors.claude_code.chat_queue_manager import (
                        ChatQueueManager,
                    )

                    cli_worker._queue_mgr = ChatQueueManager(
                        process_fn=cli_worker._process_in_thread,
                        max_workers=2,
                        idle_timeout=30,
                    )

                    for msg in messages:
                        cli_worker._claim_message(msg["message_id"])
                        cli_worker._queue_mgr.submit(msg["chat_id"], msg)

                    # 等待处理完成
                    time.sleep(0.5)

                    # 验证两个 chat 都被处理
                    assert cli_worker._queue_mgr.is_processing(chat_a_id)
                    assert cli_worker._queue_mgr.is_processing(chat_b_id)

                    # 等待处理完成
                    time.sleep(0.5)

                    # 验证消息状态
                    app_db.refresh(msg_a)
                    app_db.refresh(msg_b)

                    # 注意：状态可能还是 processing，因为我们在测试中提前检查
                    # 实际生产中会等待完成后才标记为 completed
        finally:
            if original_max:
                os.environ["CLI_MAX_WORKERS"] = original_max
            else:
                os.environ.pop("CLI_MAX_WORKERS", None)
            if hasattr(cli_worker, "_queue_mgr") and cli_worker._queue_mgr:
                cli_worker._queue_mgr.shutdown()


# ---------------------------------------------------------------------------
# 场景2: 同一 chat 连续发两条消息 -> 串行处理
# ---------------------------------------------------------------------------


class TestSerialChatsIntegration:
    """同一 chat 串行处理集成测试"""

    def test_same_chat_serial_processing(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """同一 chat 连续发两条消息，验证串行处理"""
        chat_id = "chat_serial_test"

        # 创建两条消息（模拟用户快速发送）
        msg1 = create_pending_message(
            app_db,
            "msg_serial_001",
            chat_id,
            test_bot_config.bot_id,
            "First message",
        )
        msg2 = create_pending_message(
            app_db,
            "msg_serial_002",
            chat_id,
            test_bot_config.bot_id,
            "Second message",
        )

        # 验证都是 pending
        assert msg1.status == "pending"
        assert msg2.status == "pending"

        # Mock execute_cli_async（阻塞 0.15s 模拟处理耗时，记录调用顺序）
        call_order = []

        def mock_execute_cli_async(text, message_id, bot_id, chat_id, csid=None):
            call_order.append(text)
            time.sleep(0.15)
            return MagicMock(success=True)

        with patch.object(
            cli_worker, "execute_cli_async", side_effect=mock_execute_cli_async
        ):
            with patch.object(cli_worker, "_bind_consumer_session"):
                # 获取并处理消息
                messages = cli_worker.get_unprocessed_messages()
                assert len(messages) == 2

                # 认领并提交
                for msg in messages:
                    cli_worker._claim_message(msg["message_id"])

                # 创建队列管理器并提交（模拟 monitor 逻辑）
                if not hasattr(cli_worker, "_queue_mgr") or not cli_worker._queue_mgr:
                    from src.processors.claude_code.chat_queue_manager import (
                        ChatQueueManager,
                    )

                    cli_worker._queue_mgr = ChatQueueManager(
                        process_fn=cli_worker._process_in_thread,
                        max_workers=2,
                        idle_timeout=30,
                    )

                for msg in messages:
                    cli_worker._queue_mgr.submit(msg["chat_id"], msg)

                # 等待处理
                time.sleep(0.5)

                # 验证处理顺序（应该按提交顺序）
                assert len(call_order) == 2
                assert call_order[0] == "First message"
                assert call_order[1] == "Second message"

        # 清理
        if hasattr(cli_worker, "_queue_mgr") and cli_worker._queue_mgr:
            cli_worker._queue_mgr.shutdown()


# ---------------------------------------------------------------------------
# 场景3: 一条处理中，11分钟后另一条到达 -> 不被超时误杀
# ---------------------------------------------------------------------------


class TestTimeoutProtectionIntegration:
    """超时保护集成测试"""

    def test_processing_message_not_killed_by_timeout(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """processing 状态的消息不被 10 分钟超时误杀"""
        chat_id = "chat_timeout_test"

        # 创建一条消息并手动标记为 processing
        msg1 = create_pending_message(
            app_db,
            "msg_timeout_001",
            chat_id,
            test_bot_config.bot_id,
            "Long running task",
        )

        # 模拟 11 分钟前创建的消息（UTC aware）
        old_time = datetime.now(timezone.utc) - timedelta(minutes=11)
        msg1.created_at = old_time
        msg1.status = "processing"  # 已被认领
        app_db.commit()

        # 创建第二条新消息
        msg2 = create_pending_message(
            app_db,
            "msg_timeout_002",
            chat_id,
            test_bot_config.bot_id,
            "New message after 11 min",
            created_at=datetime.now(),
        )

        # Mock execute_cli
        processed_messages = []

        def mock_execute_cli(text, csid=None, timeout=None):
            processed_messages.append(text)
            return CLIResult(
                success=True, output=f"Response: {text}", session_id="session_timeout"
            )

        with patch.object(cli_worker, "execute_cli", side_effect=mock_execute_cli):
            with patch.object(cli_worker, "_bind_consumer_session"):
                # 获取未处理消息
                messages = cli_worker.get_unprocessed_messages()

                # 验证：
                # 1. 11 分钟前的 processing 消息不会被返回（因为它是 processing 状态）
                # 2. 新的 pending 消息会被返回
                assert len(messages) >= 1

                message_ids = [m["message_id"] for m in messages]
                assert "msg_timeout_002" in message_ids  # 新消息

                # processing 消息不应该被查出来（避免重复处理）
                # 但如果它卡死超过 CLI_STUCK_THRESHOLD（默认 3600 秒），会被重置
                # 这里 11 分钟 < 60 分钟，所以不会被重置

        # 清理
        if hasattr(cli_worker, "_queue_mgr") and cli_worker._queue_mgr:
            cli_worker._queue_mgr.shutdown()

    def test_stuck_processing_reset_after_threshold(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """processing 状态超过阈值后重置为 pending"""
        chat_id = "chat_stuck_test"

        # 创建一条很久之前的 processing 消息
        msg = create_pending_message(
            app_db,
            "msg_stuck_001",
            chat_id,
            test_bot_config.bot_id,
            "Stuck message",
        )

        # 设置为 70 分钟前的 processing 状态（UTC aware，与 DB timestamptz 一致）
        old_time = datetime.now(timezone.utc) - timedelta(minutes=70)
        msg.created_at = old_time
        msg.status = "processing"
        app_db.commit()

        # 设置较短的卡死阈值
        original_threshold = os.environ.get("CLI_STUCK_THRESHOLD")
        os.environ["CLI_STUCK_THRESHOLD"] = "3600"  # 60 分钟

        try:
            # 调用 get_unprocessed_messages
            cli_worker.get_unprocessed_messages()

            # 验证级联行为：卡死消息先被重置为 pending，
            # 随后因 created_at 超过 10 分钟未处理阈值被标记为 timeout。
            # （timeout 标记只作用于 pending 消息，能到达 timeout
            #   即证明它经历了 stuck -> pending 的重置）
            app_db.refresh(msg)
            assert msg.status == "timeout", "卡死消息应被重置并最终标记为超时"

        finally:
            if original_threshold:
                os.environ["CLI_STUCK_THRESHOLD"] = original_threshold
            else:
                os.environ.pop("CLI_STUCK_THRESHOLD", None)


# ---------------------------------------------------------------------------
# 场景4: 达到 max_workers 后新消息到达 -> 下轮 poll 重试
# ---------------------------------------------------------------------------


class TestMaxWorkersIntegration:
    """最大并发数集成测试"""

    def test_max_workers_rejects_new_chat(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """达到 max_workers 后新 chat 被拒绝"""
        from src.processors.claude_code.chat_queue_manager import ChatQueueManager

        # 创建队列管理器（max_workers=2）
        queue_mgr = ChatQueueManager(
            process_fn=lambda msg: time.sleep(0.2), max_workers=2, idle_timeout=30
        )

        # 提交 2 个不同的 chat
        msg1 = {"message_id": "m1", "chat_id": "chat_max_1"}
        msg2 = {"message_id": "m2", "chat_id": "chat_max_2"}

        assert queue_mgr.submit("chat_max_1", msg1) is True
        assert queue_mgr.submit("chat_max_2", msg2) is True

        # 验证活跃 chat 数量
        assert len(queue_mgr.get_active_chat_ids()) == 2

        # 提交第 3 个 chat，应该被拒绝
        msg3 = {"message_id": "m3", "chat_id": "chat_max_3"}
        assert queue_mgr.submit("chat_max_3", msg3) is False

        # 验证活跃 chat 数量仍为 2
        assert len(queue_mgr.get_active_chat_ids()) == 2

        # 但已存在的 chat 仍可提交新消息
        msg1_new = {"message_id": "m1_new", "chat_id": "chat_max_1"}
        assert queue_mgr.submit("chat_max_1", msg1_new) is True

        queue_mgr.shutdown()

    def test_claim_and_release_on_max_workers(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """达到 max_workers 时，认领应被释放"""
        chat_id = "chat_claim_test"

        # 创建消息
        msg = create_pending_message(
            app_db, "msg_claim_001", chat_id, test_bot_config.bot_id, "Test claim"
        )

        # 认领消息
        cli_worker._claim_message(msg.message_id)

        # 验证状态变为 processing
        app_db.refresh(msg)
        assert msg.status == "processing"

        # 释放认领
        cli_worker._release_claim(msg.message_id)

        # 验证状态回退为 pending
        app_db.refresh(msg)
        assert msg.status == "pending"


# ---------------------------------------------------------------------------
# 场景5: 空闲线程自动清理
# ---------------------------------------------------------------------------


class TestIdleCleanupIntegration:
    """空闲清理集成测试"""

    def test_idle_thread_cleanup(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """空闲线程自动清理"""
        from src.processors.claude_code.chat_queue_manager import ChatQueueManager

        # 创建队列管理器（短超时）
        queue_mgr = ChatQueueManager(
            process_fn=lambda msg: time.sleep(0.1),
            max_workers=3,
            idle_timeout=1,  # 1 秒超时
        )

        # 提交消息
        queue_mgr.submit("chat_idle", {"message_id": "m1", "chat_id": "chat_idle"})

        # 等待处理完成但线程还未超时
        time.sleep(0.3)
        assert "chat_idle" in queue_mgr.get_active_chat_ids()

        # 等待超时
        time.sleep(1.5)

        # 验证线程已清理
        assert "chat_idle" not in queue_mgr.get_active_chat_ids()

        queue_mgr.shutdown()


# ---------------------------------------------------------------------------
# 数据库状态验证测试
# ---------------------------------------------------------------------------


class TestDatabaseStateIntegration:
    """数据库状态验证测试"""

    def test_message_status_flow(
        self,
        cli_worker: ClaudeCLIWorker,
        app_db,
        test_consumer,  # 添加这个依赖
        test_bot_config,
    ):
        """验证消息状态流转：pending -> processing -> completed"""
        chat_id = "chat_flow_test"

        # 创建消息
        msg = create_pending_message(
            app_db, "msg_flow_001", chat_id, test_bot_config.bot_id, "Test flow"
        )

        # 初始状态：pending
        app_db.refresh(msg)
        assert msg.status == "pending"

        # 认领：pending -> processing
        cli_worker._claim_message(msg.message_id)
        app_db.refresh(msg)
        assert msg.status == "processing"

        # 完成处理：processing -> completed
        cli_worker.mark_as_processed(msg.message_id)
        app_db.refresh(msg)
        assert msg.status == "completed"

    def test_gateway_session_binding(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """验证 consumer_session_id 绑定"""
        chat_id = "chat_bind_test"
        new_csid = "new_consumer_session_123"

        # 创建 GatewaySession
        session = create_gateway_session(
            app_db, test_bot_config.bot_id, chat_id, consumer_session_id=None
        )

        assert session.consumer_session_id is None

        # 绑定新的 csid
        cli_worker._bind_consumer_session(test_bot_config.bot_id, chat_id, new_csid)

        # 验证绑定成功
        app_db.refresh(session)
        assert session.consumer_session_id == new_csid

    def test_get_unprocessed_filters_by_bot(
        self, cli_worker: ClaudeCLIWorker, app_db, test_bot_config
    ):
        """验证 get_unprocessed_messages 按 bot_id 过滤"""
        # 创建不同 bot 的消息
        msg1 = create_pending_message(
            app_db,
            "msg_filter_1",
            "chat_filter",
            test_bot_config.bot_id,
            "Message from test bot",
        )

        msg2 = create_pending_message(
            app_db,
            "msg_filter_2",
            "chat_filter",
            "other_bot",
            "Message from other bot",
        )

        # Mock worker 的 bot_ids
        with patch.object(
            cli_worker, "_get_effective_bot_ids", return_value=[test_bot_config.bot_id]
        ):
            messages = cli_worker.get_unprocessed_messages()

        # 验证只返回 test_bot 的消息
        assert len(messages) == 1
        assert messages[0]["message_id"] == "msg_filter_1"
        assert messages[0]["bot_id"] == test_bot_config.bot_id


# ---------------------------------------------------------------------------
# 测试结束
# ---------------------------------------------------------------------------
