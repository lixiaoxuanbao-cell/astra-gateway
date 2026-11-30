"""
Claude Code CLI Worker

复用 RPA 架构，通过 subprocess 调用 Claude CLI 替代剪贴板注入。

核心区别:
- RPA 模式: 剪贴板 + AppleScript 注入终端窗口
- CLI 模式: subprocess 调用 `claude -p` 命令（异步执行）

复用组件:
- 消息轮询逻辑 (BaseRPABridge)
- 会话查询逻辑 (_get_gateway_session)
- Session 绑定逻辑 (on_injection_success)

并行处理:
- 使用 ChatQueueManager 实现不同 chat 并行，同 chat 串行
- 每个 chat_id 独立队列 + 工作线程
- 消息认领机制防止超时误杀

T011 改造:
- execute_cli() 改为异步执行（subprocess.Popen）
- 不再等待 CLI 返回结果
- 回复由 ~/.claude/hooks/transcript_watcher.py 实时推送
"""

import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple

from src.core.database import get_db_session
from src.models.gateway_session import GatewaySession
from src.models.received_message import ReceivedMessage
from src.processors.base_rpa import BaseRPABridge
from src.processors.claude_code.chat_queue_manager import ChatQueueManager
from src.processors.message_merger import merge_messages_by_window
from src.services.sender_service import SenderService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CLIResult:
    """CLI 执行结果（保留用于向后兼容，但不再使用）"""

    success: bool
    output: Optional[str] = None
    session_id: Optional[str] = None
    error: Optional[str] = None


@dataclass(frozen=True)
class AsyncCLIContext:
    """异步 CLI 执行上下文

    T011: CLI 异步执行后返回的上下文信息
    """

    process: subprocess.Popen
    session_id: Optional[str]
    jsonl_path: Optional[Path]
    message_id: str
    bot_id: str
    chat_id: str


class ClaudeCLIWorker(BaseRPABridge):
    """
    Claude Code CLI Worker

    继承 BaseRPABridge，复用消息轮询和会话管理逻辑。
    仅替换注入方式：subprocess 调用替代剪贴板注入。

    并行处理特性：
    - 覆写 monitor() 使用 ChatQueueManager 替代串行循环
    - 覆写 get_unprocessed_messages() 支持 processing 状态
    - 覆写 stop() 优雅关闭队列管理器
    """

    def __init__(self):
        """初始化 CLI Worker"""
        super().__init__(name="claude_cli", poll_interval=5, consumer_id="claude_code")
        self.sender = SenderService()
        self._queue_mgr: Optional[ChatQueueManager] = None
        logger.info("Claude CLI Worker initialized")

    # === 抽象方法实现 ===

    def find_target_window(self, session=None) -> dict:
        """CLI 模式不需要窗口定位

        Args:
            session: GatewaySession 对象（CLI 模式下不使用）

        Returns:
            固定返回 {'found': True, 'method': 'cli'}
        """
        return {"found": True, "method": "cli", "message": "CLI mode ready"}

    def inject_text(self, text: str, window_info: dict = None) -> Tuple[bool, str]:
        """CLI 模式的"注入"（此方法在 CLI 模式下不直接使用）

        CLI 模式使用 execute_cli() 方法替代传统的窗口注入。

        Args:
            text: 要注入的文本
            window_info: 窗口信息（CLI 模式下忽略）

        Returns:
            (True, "CLI mode") 始终返回成功
        """
        return True, "CLI mode"

    # === CLI 特有逻辑 ===

    def _get_jsonl_output_path(self, session_id: str) -> Optional[Path]:
        """获取 CLI 输出的 jsonl 文件路径

        Args:
            session_id: Claude CLI session_id

        Returns:
            jsonl 文件路径，如果无法确定返回 None
        """
        # Claude CLI 默认输出到 ~/.claude/projects/{project_dir}/{session_id}.jsonl
        projects_dir = Path.home() / ".claude" / "projects"

        if not projects_dir.exists():
            logger.warning(
                f"[{self.name}] Projects directory not found: {projects_dir}"
            )
            return None

        # 查找对应 session_id 的 jsonl 文件
        try:
            for project_dir in projects_dir.iterdir():
                if not project_dir.is_dir():
                    continue

                # 检查项目目录直接包含的 jsonl
                jsonl_path = project_dir / f"{session_id}.jsonl"
                if jsonl_path.exists():
                    return jsonl_path

                # 递归搜索子目录
                for jsonl_file in project_dir.glob(f"**/{session_id}.jsonl"):
                    if jsonl_file.is_file():
                        return jsonl_file

        except OSError as e:
            logger.error(f"[{self.name}] Error scanning projects directory: {e}")

        return None

    def execute_cli_async(
        self,
        text: str,
        message_id: str,
        bot_id: str,
        chat_id: str,
        csid: Optional[str] = None,
    ) -> Optional[AsyncCLIContext]:
        """
        异步执行 Claude CLI 命令（T011 改造）

        使用 subprocess.Popen 启动进程，立即返回上下文，
        不等待 CLI 执行完成。

        Args:
            text: 用户消息
            message_id: 消息 ID
            bot_id: 机器人 ID
            chat_id: 聊天 ID
            csid: consumer_session_id（用于 --resume），None 表示新开会话

        Returns:
            AsyncCLIContext: 执行上下文，失败返回 None
        """
        # 构建命令
        cmd = [
            "claude",
            "-p",
            text,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ]

        # 添加 --resume 参数（如果有 csid）
        session_id = csid
        if csid:
            cmd.extend(["--resume", csid])
            logger.info(f"Executing CLI with --resume: {csid[:8]}...")
        else:
            logger.info("Executing CLI (new session)")

        try:
            # 启动异步进程
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            logger.info(
                f"[{self.name}] CLI process started: pid={process.pid}, "
                f"message_id={message_id[:8]}..."
            )

            # 尝试获取 session_id（从 csid 或进程输出）
            # 注意：异步模式下无法立即获取 session_id，需要等待进程输出
            # 这里暂时使用 csid 作为 session_id，新会话时为 None

            # 获取 jsonl 输出路径（如果有 session_id）
            jsonl_path = None
            if session_id:
                jsonl_path = self._get_jsonl_output_path(session_id)

            # 返回异步上下文
            return AsyncCLIContext(
                process=process,
                session_id=session_id,
                jsonl_path=jsonl_path,
                message_id=message_id,
                bot_id=bot_id,
                chat_id=chat_id,
            )

        except Exception as e:
            logger.error(
                f"[{self.name}] Failed to start CLI process: {e}", exc_info=True
            )
            return None

    def execute_cli(
        self,
        text: str,
        csid: Optional[str] = None,
        timeout: int = None,
    ) -> CLIResult:
        """
        执行 Claude CLI 命令（同步版本，保留用于向后兼容）

        Args:
            text: 用户消息
            csid: consumer_session_id（用于 --resume），None 表示新开会话
            timeout: 超时时间（秒），None 表示不限制（AI 任务可能耗时较长）

        Returns:
            CLIResult: 执行结果，包含 success、output、session_id、error
        """
        # 构建命令
        cmd = [
            "claude",
            "-p",
            text,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ]
        if csid:
            cmd.extend(["--resume", csid])
            logger.info(f"Executing CLI with --resume: {csid[:8]}...")
        else:
            logger.info("Executing CLI (new session)")

        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout
            )

            # 非 0 返回码表示执行失败
            if result.returncode != 0:
                error_msg = result.stderr or result.stdout or "Unknown error"
                logger.error(
                    f"CLI failed with returncode {result.returncode}: {error_msg[:200]}"
                )
                return CLIResult(success=False, error=error_msg)

            # 解析 JSON 输出
            try:
                data = json.loads(result.stdout)
                output = data.get("result")
                session_id = data.get("session_id")

                logger.info(
                    f"CLI success, session_id: {session_id[:8] if session_id else 'None'}..."
                )
                return CLIResult(success=True, output=output, session_id=session_id)

            except json.JSONDecodeError as e:
                logger.error(f"Failed to parse CLI JSON output: {e}")
                return CLIResult(
                    success=False, error=f"JSON parse error: {e}", output=result.stdout
                )

        except subprocess.TimeoutExpired:
            logger.error(f"CLI timeout after {timeout}s")
            return CLIResult(success=False, error=f"CLI timeout after {timeout}s")

        except Exception as e:
            logger.error(f"CLI execution error: {e}", exc_info=True)
            return CLIResult(success=False, error=str(e))

    # === 并行处理逻辑 ===

    def monitor(self):
        """覆写基类 monitor()：使用 ChatQueueManager 替代串行循环

        流程：
        1. poll pending 消息
        2. merge by chat_id（已有逻辑）
        3. submit 到 ChatQueueManager（并行处理）
        """
        self._running = True
        logger.info(f"[{self.name}] Starting parallel monitor loop...")

        # 初始化队列管理器
        self._queue_mgr = ChatQueueManager(
            process_fn=self._process_in_thread,
            max_workers=int(os.environ.get("CLI_MAX_WORKERS", "8")),
            idle_timeout=int(os.environ.get("CLI_IDLE_TIMEOUT", "30")),
        )

        cleanup_counter = 0

        while self._running:
            try:
                unprocessed = self.get_unprocessed_messages()

                if unprocessed:
                    # 10秒窗口合并：同一 chat_id 的消息合并为一条
                    merged = merge_messages_by_window(unprocessed)

                    if merged:
                        logger.info(
                            f"[{self.name}] {len(unprocessed)} raw -> "
                            f"{len(merged)} merged message(s)"
                        )
                        for msg in merged:
                            message_id = msg.get("message_id")
                            chat_id = msg.get("chat_id")

                            # 认领消息：标记为 processing，防止被超时误杀
                            self._claim_message(message_id)

                            # 提交到队列管理器
                            ok = self._queue_mgr.submit(chat_id, msg)
                            if not ok:
                                # 提交失败（达到 max_workers），回退认领
                                self._release_claim(message_id)
                                logger.warning(
                                    f"Max workers reached, message {message_id} "
                                    f"queued for retry"
                                )

                cleanup_counter += 1
                if cleanup_counter >= 50:
                    self.clear_processed_messages()
                    cleanup_counter = 0

                time.sleep(self.poll_interval)

            except KeyboardInterrupt:
                logger.info(f"[{self.name}] Stopping monitor...")
                break
            except Exception as e:
                logger.error(f"[{self.name}] Monitor error: {e}", exc_info=True)
                time.sleep(5)

        # 优雅关闭队列管理器
        if self._queue_mgr:
            self._queue_mgr.shutdown()

        self._running = False

    def get_unprocessed_messages(self) -> list:
        """覆写基类方法：查询 pending 消息 + 清理卡死的 processing 消息

        逻辑：
        1. 查 status in ("pending") 的消息
        2. 清理卡死的 processing 消息（> CLI_STUCK_THRESHOLD 秒 → 重置为 pending）
        3. 返回 pending 消息列表

        Returns:
            未处理的消息字典列表
        """
        stuck_threshold = int(
            os.environ.get("CLI_STUCK_THRESHOLD", "3600")
        )  # 默认 1 小时

        try:
            with get_db_session() as db:
                # 1. 清理卡死的 processing 消息
                stuck_threshold_time = datetime.now(timezone.utc) - timedelta(
                    seconds=stuck_threshold
                )
                stuck_messages = (
                    db.query(ReceivedMessage)
                    .filter(
                        ReceivedMessage.status == "processing",
                        ReceivedMessage.created_at < stuck_threshold_time,
                    )
                    .all()
                )

                for msg in stuck_messages:
                    msg.status = "pending"
                    logger.warning(
                        f"[{self.name}] Message {msg.message_id} stuck in processing "
                        f"for >{stuck_threshold}s, reset to pending"
                    )

                if stuck_messages:
                    db.commit()
                    logger.info(
                        f"[{self.name}] Reset {len(stuck_messages)} stuck messages to pending"
                    )

                # 2. 查询 pending 消息
                query = db.query(ReceivedMessage).filter(
                    ReceivedMessage.status == "pending"
                )

                # 权限核心：强制执行 bot_id 过滤
                effective_bot_ids = self._get_effective_bot_ids(db=db)
                if not effective_bot_ids:
                    logger.warning(f"[{self.name}] 无可用 bot_id，跳过消息拉取")
                    return []
                query = query.filter(ReceivedMessage.bot_id.in_(effective_bot_ids))

                # 超时阈值：10分钟（与 DB 的 timestamptz 保持 timezone-aware）
                timeout_threshold = datetime.now(timezone.utc) - timedelta(minutes=10)

                messages = (
                    query.order_by(ReceivedMessage.created_at.asc()).limit(10).all()
                )

                result = []
                for msg in messages:
                    # 超过10分钟的消息直接标记为超时，不处理
                    if msg.created_at and msg.created_at < timeout_threshold:
                        msg.status = "timeout"
                        db.commit()
                        logger.warning(
                            f"[{self.name}] 消息 {msg.message_id} 超过10分钟未处理，标记为超时"
                        )
                        continue

                    result.append(
                        {
                            "message_id": msg.message_id,
                            "chat_id": msg.chat_id,
                            "type": msg.message_type,
                            "text": msg.content.get("text", ""),
                            "requires_tool_mode": msg.content.get(
                                "requires_tool_mode", False
                            ),
                            "timestamp": msg.created_at,
                            "has_attachments": msg.has_attachments or False,
                            "attachments": msg.attachments or [],
                            "bot_id": msg.bot_id,
                            "sender_id": msg.sender_id,
                            "session_id": getattr(msg, "session_id", None),
                            "parent_id": getattr(msg, "parent_id", None),
                            "chat_type": getattr(msg, "chat_type", None),
                        }
                    )

                return result

        except Exception as e:
            logger.error(f"[{self.name}] Error reading messages: {e}", exc_info=True)
            return []

    def _claim_message(self, message_id: str) -> None:
        """消息入队前：status → processing，防止被超时误杀

        Args:
            message_id: 消息 ID
        """
        try:
            with get_db_session() as db:
                msg = (
                    db.query(ReceivedMessage)
                    .filter(ReceivedMessage.message_id == message_id)
                    .first()
                )
                if msg and msg.status == "pending":
                    msg.status = "processing"
                    db.commit()
                    logger.debug(
                        f"[{self.name}] Message {message_id} claimed as processing"
                    )
        except Exception as e:
            logger.error(
                f"[{self.name}] Failed to claim message {message_id}: {e}",
                exc_info=True,
            )

    def _release_claim(self, message_id: str) -> None:
        """提交队列失败时：status → pending 回退

        Args:
            message_id: 消息 ID
        """
        try:
            with get_db_session() as db:
                msg = (
                    db.query(ReceivedMessage)
                    .filter(ReceivedMessage.message_id == message_id)
                    .first()
                )
                if msg and msg.status == "processing":
                    msg.status = "pending"
                    db.commit()
                    logger.debug(
                        f"[{self.name}] Message {message_id} released back to pending"
                    )
        except Exception as e:
            logger.error(
                f"[{self.name}] Failed to release message {message_id}: {e}",
                exc_info=True,
            )

    def _process_in_thread(self, message: dict) -> None:
        """工作线程回调：处理单条消息

        封装现有 process_message() 逻辑，增加异常兜底确保消息不被卡在 processing 状态。

        Args:
            message: 消息字典
        """
        message_id = message.get("message_id")
        try:
            self.process_message(message)
        except Exception as e:
            # 兜底：确保消息不被卡在 processing 状态
            logger.error(
                f"[{self.name}] Thread error for {message_id}: {e}", exc_info=True
            )
            self.mark_as_processed(message_id)

    def stop(self):
        """覆写基类 stop()：优雅关闭队列管理器"""
        if hasattr(self, "_queue_mgr") and self._queue_mgr:
            self._queue_mgr.shutdown()
        super().stop()

    # === 消息处理逻辑 ===

    def process_message(self, message: dict) -> bool:
        """处理单条消息（T011 改造：异步执行）

        Args:
            message: 消息字典，包含 message_id, text, bot_id, chat_id

        Returns
            bool: 处理成功返回 True，失败返回 False
        """
        message_id = message.get("message_id")
        text = message.get("text", "").strip()
        bot_id = message.get("bot_id")
        chat_id = message.get("chat_id")

        if not text:
            self.mark_as_processed(message_id)
            return True

        # 1. 查询 GatewaySession
        session = self._get_gateway_session(bot_id, chat_id)
        existing_csid = session.consumer_session_id if session else None

        # 2. 异步执行 CLI（不等待结果）
        cli_context = self.execute_cli_async(
            text=text,
            message_id=message_id,
            bot_id=bot_id,
            chat_id=chat_id,
            csid=existing_csid,
        )

        if cli_context is None:
            # CLI 启动失败
            error_detail = "Failed to start CLI process"
            logger.error(
                f"CLI execution failed for message {message_id}: {error_detail}"
            )
            self._push_error(bot_id, chat_id, message_id, error_detail)
            self.mark_as_processed(message_id)
            return True

        # 3. 标记消息为已处理（回复推送由 transcript_watcher hook 完成）
        self.mark_as_processed(message_id)
        return True

    def _bind_consumer_session(self, bot_id: str, chat_id: str, new_csid: str) -> None:
        """绑定 consumer_session_id 到 GatewaySession

        Args:
            bot_id: 机器人 ID
            chat_id: 聊天 ID
            new_csid: 新的 consumer_session_id
        """
        if not new_csid or not bot_id or not chat_id:
            return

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
                session.consumer_session_id = new_csid
                db.commit()
                logger.info(
                    f"Bound consumer_session {new_csid} to gateway_session {session.session_id}"
                )

    def _push_output(self, bot_id: str, chat_id: str, output: str) -> None:
        """推送 CLI 输出到用户

        Args:
            bot_id: 机器人 ID
            chat_id: 聊天 ID
            output: CLI 输出内容
        """
        if not output or not bot_id or not chat_id:
            return

        max_length = 40000
        if len(output) > max_length:
            output = output[:max_length] + "\n... (输出已截断)"

        try:
            self.sender.send_card(
                bot_id=bot_id, chat_id=chat_id, title="AI 回复", content=output
            )
            logger.info(f"Output pushed to chat {chat_id}")
        except Exception as e:
            logger.error(f"Failed to push output: {e}")

    def _push_error(
        self, bot_id: str, chat_id: str, message_id: str, error: str
    ) -> None:
        """推送 CLI 错误到用户

        Args:
            bot_id: 机器人 ID
            chat_id: 聊天 ID
            message_id: 消息 ID
            error: 错误信息
        """
        if not bot_id or not chat_id:
            return

        # 截断过长错误信息
        display_error = error[:500] if error else "Unknown error"

        try:
            self.sender.send_card(
                bot_id=bot_id,
                chat_id=chat_id,
                title="CLI 执行错误",
                content=f"消息 `{message_id}` 处理失败：\n\n{display_error}",
            )
            logger.info(f"Error notification pushed to chat {chat_id}")
        except Exception as e:
            logger.error(f"Failed to push error notification: {e}")


if __name__ == "__main__":
    # 启动 CLI Worker
    worker = ClaudeCLIWorker()
    worker.monitor()
