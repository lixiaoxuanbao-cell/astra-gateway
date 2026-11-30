"""Tests for src/core/health module (TD-21)."""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.health import (
    check_database,
    check_pid_file,
    run_health_checks,
)

# ---------------------------------------------------------------------------
# check_pid_file
# ---------------------------------------------------------------------------


class TestCheckPidFile:
    """Unit tests for PID-file based process liveness check."""

    def test_missing_file_returns_not_running(self, tmp_path: Path):
        assert check_pid_file(tmp_path / "nonexistent.pid") == "not_running"

    def test_valid_pid_returns_ok(self, tmp_path: Path):
        pid_file = tmp_path / "test.pid"
        pid_file.write_text(str(os.getpid()))
        assert check_pid_file(pid_file) == "ok"

    def test_stale_pid_returns_not_running(self, tmp_path: Path):
        pid_file = tmp_path / "test.pid"
        # PID 99999999 is almost certainly not running
        pid_file.write_text("99999999")
        assert check_pid_file(pid_file) == "not_running"

    def test_invalid_pid_content_returns_not_running(self, tmp_path: Path):
        pid_file = tmp_path / "test.pid"
        pid_file.write_text("not-a-number")
        assert check_pid_file(pid_file) == "not_running"

    def test_permission_error_returns_ok(self, tmp_path: Path):
        """If os.kill raises PermissionError the process exists."""
        pid_file = tmp_path / "test.pid"
        pid_file.write_text("12345")
        with patch("os.kill", side_effect=PermissionError):
            assert check_pid_file(pid_file) == "ok"

    def test_whitespace_around_pid_is_stripped(self, tmp_path: Path):
        pid_file = tmp_path / "test.pid"
        pid_file.write_text(f"  {os.getpid()}  \n")
        assert check_pid_file(pid_file) == "ok"


# ---------------------------------------------------------------------------
# check_database
# ---------------------------------------------------------------------------


class TestCheckDatabase:
    """Unit tests for database connectivity check."""

    @patch("src.core.database._load_database_url")
    @patch("src.core.health.create_engine")
    def test_healthy_db_returns_ok(self, mock_create_engine, mock_url):
        mock_url.return_value = "postgresql://localhost/test"
        mock_conn = MagicMock()
        mock_engine = MagicMock()
        mock_engine.connect.return_value.__enter__ = lambda _: mock_conn
        mock_engine.connect.return_value.__exit__ = MagicMock(return_value=False)
        mock_create_engine.return_value = mock_engine

        assert check_database() == "ok"
        mock_engine.dispose.assert_called_once()

    @patch("src.core.database._load_database_url")
    def test_missing_database_url_returns_error(self, mock_url):
        mock_url.side_effect = RuntimeError("DATABASE_URL not set")
        result = check_database()
        assert result.startswith("error:")

    @patch("src.core.database._load_database_url")
    @patch("src.core.health.create_engine")
    def test_connection_failure_returns_error(self, mock_create_engine, mock_url):
        mock_url.return_value = "postgresql://localhost/test"
        mock_engine = MagicMock()
        mock_engine.connect.side_effect = Exception("connection refused")
        mock_create_engine.return_value = mock_engine

        result = check_database()
        assert result.startswith("error:")
        assert "connection refused" in result

    @patch("src.core.database._load_database_url")
    @patch("src.core.health.create_engine")
    def test_error_message_truncated_to_100_chars(self, mock_create_engine, mock_url):
        mock_url.return_value = "postgresql://localhost/test"
        mock_engine = MagicMock()
        long_msg = "x" * 200
        mock_engine.connect.side_effect = Exception(long_msg)
        mock_create_engine.return_value = mock_engine

        result = check_database()
        # "error: " prefix + at most 100 chars of the message
        assert len(result) <= len("error: ") + 100


# ---------------------------------------------------------------------------
# run_health_checks
# ---------------------------------------------------------------------------


class TestRunHealthChecks:
    """Unit tests for the aggregate health check."""

    @patch("src.core.health._is_containerized", return_value=True)
    @patch("src.core.health.check_database", return_value="ok")
    def test_container_mode_delegates_external_process_checks(
        self, mock_db, mock_containerized
    ):
        result = run_health_checks()
        assert result["status"] == "healthy"
        assert result["checks"] == {
            "db": "ok",
            "websocket": "external",
            "rpa": "external",
        }

    @patch("src.core.health._is_containerized", return_value=False)
    @patch("src.core.health.check_database", return_value="ok")
    @patch("src.core.health.check_pid_file", return_value="ok")
    def test_all_ok_returns_healthy(self, mock_pid, mock_db, mock_containerized):
        result = run_health_checks()
        assert result["status"] == "healthy"
        assert result["checks"]["db"] == "ok"
        assert result["checks"]["websocket"] == "ok"
        assert result["checks"]["rpa"] == "ok"

    @patch("src.core.health._is_containerized", return_value=False)
    @patch("src.core.health.check_database", return_value="error: timeout")
    @patch("src.core.health.check_pid_file", return_value="not_running")
    def test_all_failed_returns_unhealthy(self, mock_pid, mock_db, mock_containerized):
        result = run_health_checks()
        assert result["status"] == "unhealthy"

    @patch("src.core.health._is_containerized", return_value=False)
    @patch("src.core.health.check_database", return_value="ok")
    @patch("src.core.health.check_pid_file", return_value="not_running")
    def test_partial_failure_returns_degraded(
        self, mock_pid, mock_db, mock_containerized
    ):
        result = run_health_checks()
        assert result["status"] == "degraded"

    @patch("src.core.health._is_containerized", return_value=False)
    @patch("src.core.health.check_database", return_value="error: timeout")
    @patch("src.core.health.check_pid_file")
    def test_only_db_down_returns_degraded(self, mock_pid, mock_db, mock_containerized):
        mock_pid.return_value = "ok"
        result = run_health_checks()
        assert result["status"] == "degraded"
        assert result["checks"]["db"].startswith("error:")
