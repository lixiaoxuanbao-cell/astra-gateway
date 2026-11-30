"""
RPA consumer_id 解析 fast-fail 测试（2026-10-04 事故修复）

场景回放：8月26 RPA 启动瞬间 Postgres 不可用，init 解析异常被吞，
self.consumer_id 永久停留在名字 'claude_code'，与 DB 中真实 ID 失配，
此后每条消息查不到 GatewaySession → 新开终端 → 回写同样失配 → 死循环 5 周。

修复后行为：
  ① __init__ 用 strict=True 解析，DB 异常直接 fast-fail（SystemExit(1)），
    交由 launchd KeepAlive 在 DB 恢复后自动重拉；
  ② 非严格调用（默认）保持吞异常返回原值，兼容既有调用方。
"""

from unittest.mock import MagicMock, patch

import pytest

from src.processors.base_rpa import BaseRPABridge

pytestmark = pytest.mark.unit


class FastFailTestBridge(BaseRPABridge):
    """绕开锁/总线初始化的最小可测子类"""

    def __init__(self):  # noqa: D107 — 故意不调 super().__init__
        self.name = "fastfail_bridge"

    def find_target_window(self, session=None) -> dict:  # pragma: no cover
        return {"found": False}

    def inject_text(self, text: str) -> tuple:  # pragma: no cover
        return False, "not expected to be called"


def test_init_fast_fail_when_db_unreachable():
    """DB 不可达时 init 必须 SystemExit(1)，绝不带未解析名字运行"""
    bridge = FastFailTestBridge.__new__(FastFailTestBridge)
    with patch(
        "src.processors.base_rpa.get_db_session",
        side_effect=RuntimeError("connection refused"),
    ):
        with pytest.raises(SystemExit) as exc_info:
            BaseRPABridge.__init__(bridge, name="cc", consumer_id="claude_code")
    assert exc_info.value.code == 1


def test_non_strict_resolution_swallows_db_error():
    """非严格模式保持旧行为：吞异常返回原值"""
    bridge = FastFailTestBridge()
    with patch(
        "src.processors.base_rpa.get_db_session",
        side_effect=RuntimeError("boom"),
    ):
        assert bridge._resolve_consumer_id("claude_code") == "claude_code"


def test_strict_resolution_reraises_db_error():
    """严格模式：DB 异常直接抛出供 init fast-fail"""
    bridge = FastFailTestBridge()
    with patch(
        "src.processors.base_rpa.get_db_session",
        side_effect=RuntimeError("boom"),
    ):
        with pytest.raises(RuntimeError, match="boom"):
            bridge._resolve_consumer_id("claude_code", strict=True)


def test_resolution_success_returns_real_id():
    """正常解析：name → 真实 consumer_id"""
    bridge = FastFailTestBridge()
    with (
        patch(
            "src.processors.base_rpa.get_db_session",
            return_value=MagicMock(),
        ),
        patch(
            "src.processors.base_rpa.resolve_consumer_id_or_name",
            return_value="claude_4128b6e6",
        ),
    ):
        assert bridge._resolve_consumer_id("claude_code") == "claude_4128b6e6"
