"""Antigravity language_server 环境自动发现。

IDE 每次重启后 language_server 的 gRPC 监听端口与 csrf token 都会变化，
daemon 投递前必须实时发现，不能依赖启动时的环境快照（陈旧快照曾导致
飞书消息全部堆积 pending）。

发现链路：
1. ps 找 language_server 进程，从命令行参数提取 --csrf_token；
2. lsof 列出该进程的 TCP LISTEN 端口（gRPC 端口不在参数里，只能枚举）；
3. 逐端口用 agentapi get-conversation-metadata（只读）探测，
   rc=0 且 response 非空者即真实 gRPC 端口（同进程有内部端口/HTTP 桥干扰）。
"""

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

AGENTAPI_BIN = Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi"
LS_PROCESS_HINT = "language_server"
PROBE_TIMEOUT_SECONDS = 8
_CLEAN_PATH = "/usr/local/bin:/usr/bin:/bin"


@dataclass(frozen=True)
class LSEnvironment:
    """一次成功发现的 language_server 投递环境（不可变快照）。"""

    pid: int
    grpc_port: int
    csrf_token: str
    discovered_at: float


def find_language_servers() -> list[tuple[int, list[str]]]:
    """枚举所有 language_server 进程，返回 (pid, argv) 列表。"""
    try:
        res = subprocess.run(
            ["ps", "-eo", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    found: list[tuple[int, list[str]]] = []
    for line in res.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        argv = parts[1].split()
        if not any(a.endswith("/language_server") or a == LS_PROCESS_HINT for a in argv):
            continue
        found.append((int(parts[0]), argv))
    return found


def extract_csrf_token(argv: list[str]) -> str | None:
    """从 argv 提取 csrf token，兼容 --csrf_token=X 与 --csrf_token X 两种形式。"""
    for i, arg in enumerate(argv):
        if arg.startswith("--csrf_token="):
            return arg.split("=", 1)[1] or None
        if arg == "--csrf_token" and i + 1 < len(argv):
            return argv[i + 1] or None
    return None


def parse_listen_ports(lsof_output: str) -> tuple[int, ...]:
    """解析 lsof 输出中的 LISTEN 端口（去重保序）。

    LISTEN 行以 "NAME (LISTEN)" 结尾，NAME 为倒数第二列
    （形如 127.0.0.1:64064 / [::1]:64065 / *:9000）。
    """
    ports: list[int] = []
    for line in lsof_output.splitlines():
        fields = line.split()
        if len(fields) < 3 or fields[-1] != "(LISTEN)":
            continue
        name = fields[-2]
        if ":" not in name:
            continue
        port_s = name.rsplit(":", 1)[1]
        if port_s.isdigit() and int(port_s) not in ports:
            ports.append(int(port_s))
    return tuple(ports)


def list_listen_ports(pid: int) -> tuple[int, ...]:
    """列出进程当前 TCP LISTEN 端口。"""
    try:
        res = subprocess.run(
            ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-a", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return ()
    return parse_listen_ports(res.stdout)


def probe_port(port: int, csrf_token: str, probe_conv: str) -> bool:
    """用只读命令探测端口是否为真实 gRPC 服务口（假口 rc=1 或 response 为空）。"""
    env = {
        "HOME": str(Path.home()),
        "PATH": _CLEAN_PATH,
        "ANTIGRAVITY_LS_ADDRESS": f"localhost:{port}",
        "ANTIGRAVITY_CSRF_TOKEN": csrf_token,
    }
    try:
        res = subprocess.run(
            [str(AGENTAPI_BIN), "get-conversation-metadata", probe_conv],
            env=env,
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except Exception:
        return False
    if res.returncode != 0:
        return False
    try:
        parsed = json.loads(res.stdout)
    except Exception:
        return False
    return bool(parsed.get("response"))


def discover_ls_env(probe_conv: str) -> LSEnvironment | None:
    """全量发现：找进程 → 提 csrf → 枚举端口 → 逐口探测。"""
    for pid, argv in find_language_servers():
        csrf = extract_csrf_token(argv)
        if not csrf:
            continue
        for port in list_listen_ports(pid):
            if probe_port(port, csrf, probe_conv):
                return LSEnvironment(
                    pid=pid,
                    grpc_port=port,
                    csrf_token=csrf,
                    discovered_at=time.time(),
                )
    return None


_cached_env: LSEnvironment | None = None


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def get_ls_env(probe_conv: str) -> LSEnvironment | None:
    """带缓存的发现：缓存的进程存活且端口仍在 LISTEN 则复用，否则重发现。"""
    global _cached_env
    if (
        _cached_env is not None
        and pid_alive(_cached_env.pid)
        and _cached_env.grpc_port in list_listen_ports(_cached_env.pid)
    ):
        return _cached_env
    _cached_env = discover_ls_env(probe_conv)
    return _cached_env


def invalidate_ls_env() -> None:
    """投递失败时清缓存，强制下次重新发现。"""
    global _cached_env
    _cached_env = None
