#!/usr/bin/env python3
"""
Claude Code RPA 桥接器

继承 BaseRPABridge，实现 Claude Code CLI 特有逻辑：
- Terminal/iTerm2 窗口检测
- AppleScript 粘贴注入
- 远程授权确认
- Session 捕获与绑定
"""

import logging
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# 添加项目根目录到 Python 路径
_project_root = str(Path(__file__).resolve().parent.parent.parent.parent)
sys.path.insert(0, _project_root)

# 必须在 import src 之前加载环境变量（crypto.py 在 import 时检查 ENCRYPTION_KEY）
import dotenv

dotenv.load_dotenv(Path(_project_root) / ".env", override=False)

from src.processors.base_rpa import BaseRPABridge
from src.processors.claude_code.locator import (
    ClaudeWindowLocator,
    activate_and_paste,
    find_claude_window,
)

# Setup logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("claude_rpa")


class ClaudeRPABridge(BaseRPABridge):
    def __init__(self):
        # 直接传 bot_names 恢复通讯，后续再优化为数据库查询
        super().__init__(name="claude_code", poll_interval=5, consumer_id="claude_code")

        # 授权等待状态
        self.waiting_for_approval = False
        self.approval_notified = False

        # 回复由 ~/.claude/hooks/transcript_watcher.py 实时推送。
        # 遗留 ReplyCaptureService / RPAReplyCapture 已于 2026-08 退役删除。
        logger.info("Claude RPA Bridge started (reply delivery=transcript watcher)")

    # --- 抽象方法实现 ---

    def find_target_window(self, session=None) -> dict:
        """查找 Claude Code 所在的 Terminal/iTerm2 窗口

        Args:
            session: GatewaySession 对象（可选），用于会话级别的窗口定位
        """
        if session:
            # 使用统一的 ClaudeWindowLocator
            locator = ClaudeWindowLocator()
            result = locator.find_window(session=session)
            # 转换格式以兼容旧接口
            if result.get("found"):
                return {
                    "found": True,
                    "output": f"{result.get('app', 'Terminal')} - {result.get('window', '')}",
                    "app": result.get("app"),
                    "window": result.get("window"),
                    "tty": result.get("tty"),
                    "pid": result.get("pid"),
                    "session_id": result.get("session_id"),
                    "method": result.get("method"),
                }
            return {"found": False}
        else:
            # 无 session 时的降级（直接开新会话）
            locator = ClaudeWindowLocator()
            result = locator.find_window(session=None)
            if result.get("found"):
                return {
                    "found": True,
                    "output": f"{result.get('app', 'Terminal')} - {result.get('window', '')}",
                }
            return {"found": False}

    def inject_text(self, text: str, window_info: dict = None) -> tuple[bool, str]:
        """通过 AppleScript 激活窗口并粘贴文本"""
        target_app = window_info.get("app") if window_info else None
        tty = window_info.get("tty") if window_info else None
        return activate_and_paste(text, target_app=target_app, tty=tty)

    # --- Claude Code 特有逻辑：远程授权 ---

    def send_approval_request(self):
        """发送授权请求到飞书"""
        try:
            from feishu_sender import FeishuSender

            sender = FeishuSender()

            message = "Claude Code 需要授权\n\n请回复 'ok' 或 'approve' 来批准权限请求"
            success = sender.send_card(
                title="授权请求", content=message, status="yellow"
            )

            if success:
                logger.info("Approval request sent to Feishu")
                self.approval_notified = True
            else:
                logger.error("Failed to send approval request")

        except Exception as e:
            logger.error(f"Error sending approval request: {e}")

    def execute_approval(self, target_app=None):
        """执行授权操作：a + Enter"""
        try:
            if not target_app:
                window_info = find_claude_window()
                if window_info.get("found"):
                    output = window_info.get("output", "")
                    if "iTerm2" in output:
                        target_app = "iTerm2"
                    else:
                        target_app = "Terminal"
                else:
                    target_app = "Terminal"

            script = f"""
            tell application "{target_app}"
                activate
                delay 0.3
            end tell

            tell application "System Events"
                tell process "{target_app}"
                    set frontmost to true
                    delay 0.2
                    keystroke "a"
                    delay 0.3
                    keystroke return
                    return "SUCCESS"
                end tell
            end tell
            """

            result = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=10
            )

            if "SUCCESS" in result.stdout:
                logger.info(f"Approval executed: a + Enter on {target_app}")
                return True
            else:
                logger.error(f"Approval failed: {result.stderr}")
                return False

        except Exception as e:
            logger.error(f"Error executing approval: {e}")
            return False

    # --- Claude Code 特有逻辑：Session 绑定 ---

    def _capture_and_bind_consumer_session(
        self, bot_id: str, chat_id: str, window_info: dict = None
    ) -> None:
        """捕获并绑定 consumer_session_id

        优先使用 window_info 中已有的 pid/session_id（来自 find_window），
        仅在 window_info 不可用时才从前台窗口重新捕获。

        绑定规则：
        - consumer_session_id: 一旦绑定就不再更新（resume 后实际对话仍用原 session）
        - pid: 每次都更新（resume 后进程 PID 会变）

        Args:
            bot_id: 当前消息的 bot_id
            chat_id: 当前消息的 chat_id
            window_info: find_target_window() 返回的窗口信息
        """
        if not self.consumer_id:
            logger.debug(f"[{self.name}] No consumer_id, skipping session capture")
            return

        try:
            # 优先从 window_info 获取 pid 和 session_id
            pid = None
            session_id = None

            if window_info:
                pid = window_info.get("pid")
                session_id = window_info.get("session_id")

            # 新会话的 session ID 通常在首条消息注入后才创建。短暂轮询
            # PID 对应的会话文件/JSONL，避免把旧 CSID 继续绑定到新进程。
            if pid and not session_id:
                locator = ClaudeWindowLocator()
                for _ in range(10):
                    session_id = locator._read_session_id(pid)
                    if session_id:
                        break
                    time.sleep(0.5)

            # window_info 中没有有效数据时，回退到前台窗口捕获
            if not pid:
                from src.processors.claude_code.session_capture import (
                    ClaudeSessionCapture,
                )

                capture = ClaudeSessionCapture()
                result = capture.capture_active_session()
                if result:
                    session_id, pid = result
                else:
                    logger.debug(f"[{self.name}] No consumer session captured")
                    return

            # 查找对应的 GatewaySession 并更新
            from src.core.database import get_db_session
            from src.models.gateway_session import GatewaySession

            with get_db_session() as db:
                session = (
                    db.query(GatewaySession)
                    .filter(
                        GatewaySession.bot_id == bot_id,
                        GatewaySession.chat_id == chat_id,
                        GatewaySession.consumer_id == self.consumer_id,
                        GatewaySession.status == "active",
                    )
                    .first()
                )

                if session:
                    # PID 始终更新（resume 后 PID 会变）
                    old_pid = session.pid
                    session.pid = pid
                    session.process_name = self.name
                    session.last_heartbeat = datetime.now(timezone.utc)

                    # consumer_session_id 绑定逻辑
                    if not session.consumer_session_id and session_id:
                        # 首次绑定
                        session.consumer_session_id = session_id
                        logger.info(
                            f"[{self.name}] Bound consumer_session {session_id} "
                            f"(pid={pid}) to gateway_session {session.session_id}"
                        )
                    elif old_pid != pid:
                        # PID 变了（旧进程失效，新进程启动）
                        method = window_info.get("method") if window_info else None
                        if method != "resume":
                            # 非 resume 启动：替换（或清除）旧 session_id，
                            # 绝不能把不存在的旧 CSID 绑定到新 PID。
                            old_csid = session.consumer_session_id
                            session.consumer_session_id = session_id
                            self._kill_transcript_watcher(old_csid)
                            logger.info(
                                f"[{self.name}] PID {old_pid} -> {pid}, "
                                f"consumer_session_id {old_csid} -> {session_id} "
                                f"(fresh start)"
                            )
                        else:
                            logger.info(
                                f"[{self.name}] PID {old_pid} -> {pid}, "
                                f"consumer_session_id preserved: "
                                f"{session.consumer_session_id} (resume)"
                            )

                    # 回复推送兜底：确保绑定会话的 transcript watcher 在跑
                    self._spawn_transcript_watcher(session.consumer_session_id)

                    db.commit()
                else:
                    # bind 未命中意味着本次注入的会话不会被回写绑定，
                    # 下一条消息还会再开新终端 —— 必须以 warning 暴露
                    # （2026-10-04 排查教训：debug 级静默导致带病运行 5 周无感知）
                    logger.warning(
                        f"[{self.name}] No active gateway_session found for binding "
                        f"(bot={bot_id}, chat={chat_id}, consumer={self.consumer_id})"
                    )

        except Exception as e:
            logger.warning(f"[{self.name}] Session capture failed: {e}")

    def _spawn_transcript_watcher(self, csid: str) -> None:
        """确保该 consumer session 的 transcript watcher 在跑（回复推送兜底）。

        SessionStart/PostToolUse hook 依赖 Claude Code 进程内事件，
        纯文本回复（无工具调用）的会话可能始终不触发任何 hook，
        回复永远推不回飞书 —— 绑定会话后由 RPA 主动拉起 watcher。

        pgrep 去重；transcript 按 ~/.claude/projects/*/<csid>.jsonl 定位，
        未落盘则跳过（由 hook 侧等待逻辑覆盖）。
        """
        if not csid:
            return
        hooks_dir = Path.home() / ".claude" / "hooks"
        watcher = hooks_dir / "transcript_watcher.py"
        if not watcher.exists():
            logger.debug(f"[{self.name}] transcript_watcher.py not found, skip")
            return
        try:
            running = subprocess.run(
                ["pgrep", "-f", f"transcript_watcher.py.*{csid}"],
                capture_output=True,
            )
            if running.returncode == 0:
                return

            hits = list((Path.home() / ".claude" / "projects").glob(f"*/{csid}.jsonl"))
            if not hits:
                logger.info(
                    f"[{self.name}] transcript not found for {csid}, "
                    f"skip watcher spawn"
                )
                return

            subprocess.Popen(
                [sys.executable, str(watcher), str(hits[0]), csid],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            logger.info(f"[{self.name}] Spawned transcript watcher for {csid}")
        except Exception as e:
            logger.warning(f"[{self.name}] Spawn watcher failed: {e}")

    @staticmethod
    def _kill_transcript_watcher(csid: str) -> None:
        """会话被替换（fresh start）时清理旧 watcher，避免空转僵尸进程"""
        if not csid:
            return
        try:
            subprocess.run(
                ["pkill", "-f", f"transcript_watcher.py.*{csid}"],
                capture_output=True,
            )
        except Exception as e:
            logger.warning(f"Kill transcript watcher failed: {e}")

    def on_injection_success(
        self, bot_id: str, chat_id: str, window_info: dict = None
    ) -> None:
        """注入成功回调：捕获并绑定 consumer_session_id

        此方法由 base_rpa._inject_with_retry 在注入成功后调用。
        """
        self._capture_and_bind_consumer_session(
            bot_id, chat_id, window_info=window_info
        )

    def process_message(self, message: dict) -> bool:
        """扩展基类消息处理：增加授权确认拦截"""
        message_id = message.get("message_id")
        text = message.get("text", "").strip()

        # 授权确认拦截
        if self.waiting_for_approval and text.lower() in [
            "ok",
            "approve",
            "确认",
            "授权",
        ]:
            logger.info(f"Approval received: {text}")

            success = self.execute_approval()
            if success:
                try:
                    from feishu_sender import FeishuSender

                    sender = FeishuSender()
                    sender.send_text("授权已执行")
                except Exception:
                    pass

                self.waiting_for_approval = False
                self.approval_notified = False

            self.mark_as_processed(message_id)
            return True

        # 非授权消息：走基类通用处理
        return super().process_message(message)


if __name__ == "__main__":
    bridge = ClaudeRPABridge()
    bridge.monitor()
