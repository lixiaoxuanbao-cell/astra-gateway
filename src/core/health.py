"""
Health check utilities for Astra Gateway.

Checks database connectivity, WebSocket receiver, and RPA process liveness.
Each checker returns a simple status string; the aggregate function computes
the overall system health from individual results.
"""

import os
from pathlib import Path
from typing import Dict

from sqlalchemy import create_engine, text

# Project root — two levels up from src/core/
_PROJECT_DIR = Path(__file__).resolve().parent.parent.parent

# PID file locations (match scripts/start_all.sh)
_WS_PID_FILE = _PROJECT_DIR / "data" / "websocket_receiver.pid"
_RPA_PID_FILE = _PROJECT_DIR / "data" / "claude_rpa.pid"

# DB health-check timeout in milliseconds
_DB_STATEMENT_TIMEOUT_MS = 2000


def _is_containerized() -> bool:
    """Return whether the API is running inside a container.

    PID files describe host processes and cannot be inspected reliably from
    the API container. Docker/launchd liveness is verified by the deployment
    layer instead of being reported as a false application failure.
    """
    return Path("/.dockerenv").exists()


def check_pid_file(pid_file: Path) -> str:
    """Check whether a process identified by a PID file is alive.

    Returns:
        "ok"          – PID file exists and process is running.
        "not_running" – PID file missing, stale, or process gone.
    """
    if not pid_file.exists():
        return "not_running"
    try:
        pid = int(pid_file.read_text().strip())
        # signal 0 doesn't kill — just checks existence
        os.kill(pid, 0)
        return "ok"
    except (ProcessLookupError, ValueError):
        return "not_running"
    except PermissionError:
        # Process exists but owned by another user
        return "ok"


def check_database() -> str:
    """Verify PostgreSQL connectivity with a 2-second timeout.

    Uses a throwaway engine so the health probe never interferes with
    the application's connection pool.

    Returns:
        "ok"             – SELECT 1 succeeded within timeout.
        "error: <msg>"   – Connection or query failed.
    """
    try:
        from src.core.database import _load_database_url

        database_url = _load_database_url()
        engine = create_engine(
            database_url,
            connect_args={
                "options": f"-c statement_timeout={_DB_STATEMENT_TIMEOUT_MS}",
                "connect_timeout": 2,
            },
            pool_pre_ping=False,
            pool_size=1,
            max_overflow=0,
        )
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return "ok"
        finally:
            engine.dispose()
    except Exception as exc:
        # Truncate to avoid leaking long tracebacks
        return f"error: {str(exc)[:100]}"


def run_health_checks() -> Dict:
    """Run all health checks and return a structured result.

    Returns a dict with:
        status  – "healthy" | "degraded" | "unhealthy"
        checks  – per-component status map
    """
    db_status = check_database()

    if _is_containerized():
        checks = {
            "db": db_status,
            "websocket": "external",
            "rpa": "external",
        }
        status = "healthy" if db_status == "ok" else "unhealthy"
        return {"status": status, "checks": checks}

    checks = {
        "db": db_status,
        "websocket": check_pid_file(_WS_PID_FILE),
        "rpa": check_pid_file(_RPA_PID_FILE),
    }

    values = list(checks.values())
    if all(v == "ok" for v in values):
        status = "healthy"
    elif all(v != "ok" for v in values):
        status = "unhealthy"
    else:
        status = "degraded"

    return {"status": status, "checks": checks}
