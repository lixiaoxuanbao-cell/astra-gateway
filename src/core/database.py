"""
Database module for Astra Gateway
Provides database session management and utilities

Engine and session factory are lazily initialized on first use
to avoid triggering database connections at import time (TD-11).
"""

import os
import threading
from typing import Generator, Optional

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session, sessionmaker

# Base is safe to create at module level — no DB connection involved.
Base = declarative_base()

# ---------------------------------------------------------------------------
# Lazy engine / session factory (thread-safe, double-check locking)
# ---------------------------------------------------------------------------
_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker] = None
_init_lock = threading.Lock()


def _load_database_url() -> str:
    """Load DATABASE_URL from environment, with optional dotenv support."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is required. "
            "Example: postgresql://user:password@localhost:5432/astra_gateway"
        )
    return url


def get_engine() -> Engine:
    """Return the shared engine, creating it on first call (thread-safe)."""
    global _engine
    if _engine is not None:
        return _engine

    with _init_lock:
        # Double-check after acquiring lock
        if _engine is not None:
            return _engine

        database_url = _load_database_url()
        _engine = create_engine(
            database_url,
            echo=False,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
            pool_recycle=3600,
        )
    return _engine


def _get_session_factory() -> sessionmaker:
    """Return the shared session factory, creating it on first call."""
    global _session_factory
    if _session_factory is not None:
        return _session_factory

    # Resolve engine BEFORE acquiring _init_lock to avoid deadlock:
    # get_engine() uses the same _init_lock internally.
    engine = get_engine()

    with _init_lock:
        if _session_factory is not None:
            return _session_factory

        _session_factory = sessionmaker(
            autocommit=False,
            autoflush=False,
            bind=engine,
        )
    return _session_factory


def get_db_session() -> Session:
    """Get database session."""
    return _get_session_factory()()


def get_db() -> Generator[Session, None, None]:
    """Get database session for FastAPI dependency injection."""
    db = _get_session_factory()()
    try:
        yield db
    finally:
        db.close()
