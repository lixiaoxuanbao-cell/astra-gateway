"""antigravity_ls_discovery 单元测试（mock ps/lsof/agentapi，不触真实进程）。"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import antigravity_ls_discovery as lsd


@pytest.mark.unit
class TestExtractCsrfToken:
    def test_equals_form(self):
        argv = ["/bin/language_server", "--csrf_token=abc123", "--other"]
        assert lsd.extract_csrf_token(argv) == "abc123"

    def test_space_form(self):
        argv = ["/bin/language_server", "--csrf_token", "def456"]
        assert lsd.extract_csrf_token(argv) == "def456"

    def test_missing(self):
        assert lsd.extract_csrf_token(["/bin/language_server"]) is None

    def test_empty_value(self):
        assert lsd.extract_csrf_token(["x", "--csrf_token="]) is None


@pytest.mark.unit
class TestParseListenPorts:
    def test_basic_ipv4(self):
        out = (
            "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
            "language_ 100 devuser 6u IPv4 0x1 0t0 TCP 127.0.0.1:64064 (LISTEN)\n"
            "language_ 100 devuser 7u IPv6 0x2 0t0 TCP [::1]:64065 (LISTEN)\n"
        )
        assert lsd.parse_listen_ports(out) == (64064, 64065)

    def test_wildcard_and_dedup_noise(self):
        out = (
            "language_ 100 devuser 6u IPv4 0x1 0t0 TCP 127.0.0.1:64065 (LISTEN)\n"
            "language_ 100 devuser 7u IPv4 0x1 0t0 TCP 127.0.0.1:64065 (LISTEN)\n"
            "language_ 100 devuser 8u IPv6 0x1 0t0 TCP *:9100 (LISTEN)\n"
            "language_ 100 devuser 9u IPv4 0x1 0t0 TCP 127.0.0.1:54321->10.0.0.1:80 (ESTABLISHED)\n"
        )
        assert lsd.parse_listen_ports(out) == (64065, 9100)

    def test_no_listen(self):
        assert lsd.parse_listen_ports("nothing here") == ()


@pytest.mark.unit
class TestProbePort:
    def test_success(self, monkeypatch):
        def fake_run(cmd, env, capture_output, text, timeout):
            return subprocess.CompletedProcess(
                cmd, 0, stdout='{"response": {"conversationMetadata": {}}}', stderr=""
            )

        monkeypatch.setattr(lsd.subprocess, "run", fake_run)
        assert lsd.probe_port(64065, "tok", "conv") is True

    def test_error_rc(self, monkeypatch):
        def fake_run(cmd, env, capture_output, text, timeout):
            return subprocess.CompletedProcess(
                cmd, 1, stdout='{"response": {}, "error": "Unavailable"}', stderr=""
            )

        monkeypatch.setattr(lsd.subprocess, "run", fake_run)
        assert lsd.probe_port(64064, "tok", "conv") is False

    def test_empty_response(self, monkeypatch):
        def fake_run(cmd, env, capture_output, text, timeout):
            return subprocess.CompletedProcess(
                cmd, 0, stdout='{"response": {}}', stderr=""
            )

        monkeypatch.setattr(lsd.subprocess, "run", fake_run)
        assert lsd.probe_port(1, "tok", "conv") is False

    def test_timeout(self, monkeypatch):
        def fake_run(cmd, env, capture_output, text, timeout):
            raise subprocess.TimeoutExpired(cmd, timeout)

        monkeypatch.setattr(lsd.subprocess, "run", fake_run)
        assert lsd.probe_port(1, "tok", "conv") is False


@pytest.mark.unit
class TestDiscoverAndCache:
    def _setup(self, monkeypatch):
        monkeypatch.setattr(
            lsd,
            "find_language_servers",
            lambda: [
                (
                    52878,
                    [
                        "/Applications/Antigravity.app/Contents/Resources/bin/language_server",
                        "--csrf_token",
                        "tok-1",
                    ],
                )
            ],
        )
        monkeypatch.setattr(lsd, "list_listen_ports", lambda pid: (64064, 64065))
        monkeypatch.setattr(lsd, "pid_alive", lambda pid: True)
        probe_calls: list[int] = []
        monkeypatch.setattr(
            lsd,
            "probe_port",
            lambda port, csrf, conv: (probe_calls.append(port) or port == 64065),
        )
        return probe_calls

    def test_discovery_picks_probed_port(self, monkeypatch):
        calls = self._setup(monkeypatch)
        env = lsd.discover_ls_env("conv")
        assert env is not None and env.grpc_port == 64065
        assert env.csrf_token == "tok-1" and env.pid == 52878
        assert calls == [64064, 64065]

    def test_discovery_no_match(self, monkeypatch):
        self._setup(monkeypatch)
        monkeypatch.setattr(lsd, "probe_port", lambda port, csrf, conv: False)
        assert lsd.discover_ls_env("conv") is None

    def test_cache_reuse_and_refresh(self, monkeypatch):
        self._setup(monkeypatch)
        lsd.invalidate_ls_env()
        first = lsd.get_ls_env("conv")
        assert first is not None
        # 缓存有效：进程存活 + 端口仍在 LISTEN → 不重新探测
        monkeypatch.setattr(
            lsd, "discover_ls_env", lambda conv: pytest.fail("不应重新发现")
        )
        assert lsd.get_ls_env("conv") is first
        # 进程死亡 → 重新发现
        monkeypatch.setattr(lsd, "pid_alive", lambda pid: False)
        monkeypatch.setattr(
            lsd, "discover_ls_env", lambda conv: lsd.LSEnvironment(1, 1111, "t", 0.0)
        )
        second = lsd.get_ls_env("conv")
        assert second is not None and second.grpc_port == 1111

    def test_invalidate_forces_rediscovery(self, monkeypatch):
        self._setup(monkeypatch)
        assert lsd.get_ls_env("conv") is not None
        lsd.invalidate_ls_env()
        assert lsd._cached_env is None


@pytest.mark.unit
class TestDaemonDispatchIntegration:
    """daemon.dispatch_to_antigravity 优先用自动发现结果，失败时清缓存。"""

    def _load_daemon(self, monkeypatch):
        import antigravity_daemon as daemon

        return daemon

    def test_dispatch_uses_discovered_env(self, monkeypatch):
        daemon = self._load_daemon(monkeypatch)
        fake_env = lsd.LSEnvironment(
            pid=52878, grpc_port=64065, csrf_token="tok-1", discovered_at=0.0
        )
        monkeypatch.setattr(daemon, "get_ls_env", lambda conv: fake_env)
        captured: dict = {}

        def fake_run(cmd, env, capture_output, text, timeout):
            captured.update(env)
            return subprocess.CompletedProcess(
                cmd, 0, stdout='{"response": {"sendMessage": {}}}', stderr=""
            )

        monkeypatch.setattr(daemon.subprocess, "run", fake_run)
        monkeypatch.setattr(daemon.os.path, "exists", lambda p: True)
        assert daemon.dispatch_to_antigravity("conv-1", "hello") is True
        assert captured["ANTIGRAVITY_LS_ADDRESS"] == "localhost:64065"
        assert captured["ANTIGRAVITY_CSRF_TOKEN"] == "tok-1"

    def test_dispatch_fallback_on_no_discovery(self, monkeypatch):
        daemon = self._load_daemon(monkeypatch)
        monkeypatch.setattr(daemon, "get_ls_env", lambda conv: None)
        monkeypatch.setattr(
            daemon.os,
            "environ",
            {
                "ANTIGRAVITY_LS_ADDRESS": "localhost:63084",
                "ANTIGRAVITY_CSRF_TOKEN": "stale",
            },
        )
        captured: dict = {}

        def fake_run(cmd, env, capture_output, text, timeout):
            captured.update(env)
            return subprocess.CompletedProcess(
                cmd, 1, stdout='{"error": "x"}', stderr=""
            )

        monkeypatch.setattr(daemon.subprocess, "run", fake_run)
        monkeypatch.setattr(daemon.os.path, "exists", lambda p: True)
        invalidated: list[bool] = []
        monkeypatch.setattr(
            daemon, "invalidate_ls_env", lambda: invalidated.append(True)
        )
        assert daemon.dispatch_to_antigravity("conv-1", "hello") is False
        assert captured["ANTIGRAVITY_LS_ADDRESS"] == "localhost:63084"
        assert invalidated == [True]
