"""
Pytest configuration and fixtures for Astra Gateway tests
修复版本：解决数据库隔离问题
"""

import os

# 在导入 src 模块前设置测试环境（src.core.crypto / security 在 import 时读取环境变量）
os.environ.setdefault("ENVIRONMENT", "testing")
os.environ.setdefault(
    "JWT_SECRET_KEY", "test-only-jwt-secret-key-not-for-production-use-000000"
)

from typing import Generator
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from src.core.database import Base
from src.models.consumer import Consumer


@pytest.fixture(scope="session")
def db_engine():
    """测试数据库引擎 - 使用 PostgreSQL 确保与生产环境一致"""
    test_db_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql://postgres:postgres@localhost:5432/astra_gateway_test",
    )
    engine = create_engine(test_db_url)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="function")
def db_session(db_engine) -> Generator[Session, None, None]:
    """测试数据库会话 - 每个测试函数都使用新的事务"""
    connection = db_engine.connect()
    transaction = connection.begin()

    SessionLocal = sessionmaker(bind=connection)
    session = SessionLocal()

    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(scope="function")
def mock_security_manager():
    """Mock security manager for testing"""
    return Mock()


@pytest.fixture(scope="function")
def test_consumer(db_session):
    """测试消费端 - 每个测试都创建新的消费端"""
    consumer = Consumer(
        name=f"Test Consumer {id(db_session)}",  # 使用唯一名称
        type="test",
        owner_name="Test Owner",
        owner_email="test@example.com",
        permissions=["send_message", "read_history"],
    )
    # 保存明文 api_secret（bcrypt 哈希前的原始值），供测试认证使用
    plain_api_secret = consumer._plain_api_secret
    db_session.add(consumer)
    db_session.commit()
    db_session.refresh(consumer)
    # refresh 后重新挂载，确保测试中可通过 consumer._plain_api_secret 获取
    consumer._plain_api_secret = plain_api_secret
    yield consumer
    # 不需要删除，因为每个测试后事务会回滚


@pytest.fixture(scope="function")
def test_consumer_data():
    """测试消费端数据"""
    return {
        "name": "Test Consumer",
        "consumer_type": "test",
        "owner_name": "Test Owner",
        "owner_email": "test@example.com",
        "description": "Test consumer for unit tests",
        "webhook_url": "https://example.com/webhook",
        "allowed_bots": ["bot1", "bot2"],
        "permissions": ["send_message", "read_history"],
        "rate_limit": 200,
        "created_by": "test_user",
    }


@pytest.fixture(scope="function")
def test_message_data():
    """测试消息数据"""
    return {
        "bot_id": "test_bot",
        "message_type": "text",
        "content": {"text": "Hello, world!"},
        "sender_id": "user123",
        "chat_id": "chat456",
        "status": "sent",
    }


@pytest.fixture(scope="function")
def test_notification_data():
    """测试通知数据"""
    return {
        "notification_type": "registration",
        "title": "Test Notification",
        "content": "This is a test notification",
        "severity": "info",
    }
