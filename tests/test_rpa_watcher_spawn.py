"""
RPA 绑定会话后拉起 transcript watcher（回复推送兜底）测试

背景（2026-08-24 群聊事故）：纯文本回复的会话不触发任何 PostToolUse hook，
watcher 永远不会被拉起，回复推不回飞书。RPA 在绑定 consumer_session_id
时主动 spawn，本测试验证 spawn 的三个契约：
1. watcher 已在跑（pgrep 命中）→ 不重复拉起
2. transcript 已落盘 → Popen 以 <watcher> <transcript> <csid> 启动
3. transcript 未落盘 / csid 为空 → 静默跳过
"""

import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest

from src.processors.claude_code.__main__ import ClaudeRPABridge


@pytest.fixture
def bridge():
    """只需 self.name，不触发 BaseRPABridge 构造副作用"""
    return SimpleNamespace(name="test_rpa")


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    """伪造 ~/.claude 目录结构（hooks + projects/<proj>/<csid>.jsonl）"""
    monkeypatch.setattr(
        "src.processors.claude_code.__main__.Path.home",
        classmethod(lambda cls: tmp_path),
    )
    hooks = tmp_path / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "transcript_watcher.py").write_text("# watcher")
    return tmp_path


@pytest.mark.unit
class TestSpawnTranscriptWatcher:
    def test_spawns_when_transcript_exists(self, bridge, fake_home):
        csid = "abc123"
        proj = fake_home / ".claude" / "projects" / "-Users-x-demo"
        proj.mkdir(parents=True)
        transcript = proj / f"{csid}.jsonl"
        transcript.write_text("{}")

        with (
            patch(
                "src.processors.claude_code.__main__.subprocess.run",
                return_value=MagicMock(returncode=1),  # pgrep 未命中
            ) as mock_run,
            patch("src.processors.claude_code.__main__.subprocess.Popen") as mock_popen,
        ):
            ClaudeRPABridge._spawn_transcript_watcher(bridge, csid)

        mock_popen.assert_called_once_with(
            [
                sys.executable,
                str(fake_home / ".claude" / "hooks" / "transcript_watcher.py"),
                str(transcript),
                csid,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        # pgrep 去重检查确实执行过
        assert mock_run.call_args == call(
            ["pgrep", "-f", f"transcript_watcher.py.*{csid}"],
            capture_output=True,
        )

    def test_no_spawn_when_already_running(self, bridge, fake_home):
        csid = "abc123"
        proj = fake_home / ".claude" / "projects" / "-Users-x-demo"
        proj.mkdir(parents=True)
        (proj / f"{csid}.jsonl").write_text("{}")

        with (
            patch(
                "src.processors.claude_code.__main__.subprocess.run",
                return_value=MagicMock(returncode=0),  # pgrep 命中
            ),
            patch("src.processors.claude_code.__main__.subprocess.Popen") as mock_popen,
        ):
            ClaudeRPABridge._spawn_transcript_watcher(bridge, csid)

        mock_popen.assert_not_called()

    def test_no_spawn_when_transcript_missing(self, bridge, fake_home):
        with (
            patch(
                "src.processors.claude_code.__main__.subprocess.run",
                return_value=MagicMock(returncode=1),
            ),
            patch("src.processors.claude_code.__main__.subprocess.Popen") as mock_popen,
        ):
            ClaudeRPABridge._spawn_transcript_watcher(bridge, "ghost-csid")

        mock_popen.assert_not_called()

    def test_empty_csid_noop(self, bridge, fake_home):
        with patch(
            "src.processors.claude_code.__main__.subprocess.Popen"
        ) as mock_popen:
            ClaudeRPABridge._spawn_transcript_watcher(bridge, "")
        mock_popen.assert_not_called()


@pytest.mark.unit
class TestKillTranscriptWatcher:
    def test_pkill_with_old_csid(self):
        with patch("src.processors.claude_code.__main__.subprocess.run") as mock_run:
            ClaudeRPABridge._kill_transcript_watcher("old-csid")

        mock_run.assert_called_once_with(
            ["pkill", "-f", "transcript_watcher.py.*old-csid"],
            capture_output=True,
        )

    def test_empty_csid_noop(self):
        with patch("src.processors.claude_code.__main__.subprocess.run") as mock_run:
            ClaudeRPABridge._kill_transcript_watcher("")
        mock_run.assert_not_called()
