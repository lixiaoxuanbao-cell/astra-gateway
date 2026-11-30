"""
RPA 桥接器基类

提取消息轮询、重试注入、清理策略等公共逻辑。
子类只需实现 find_target_window() 和 inject_text() 即可接入新的 RPA 目标。

第三批重构：
- 集成 message_merger（10秒窗口合并）
- 集成 path_assembler（唯一路径文本组装点）
- 移除内联路径组装逻辑

回复推送：由 ~/.claude/hooks/transcript_watcher.py 实时完成，
遗留 capture_task / ReplyCaptureService 链路已于 2026-08 退役。
"""

import fcntl
import json
import logging
import os
import sys
import time
import urllib.request
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path

from src.core.database import get_db_session

# 使用 astra_gateway 本地的消息总线
from src.core.message_bus import MessageBus
from src.processors.message_merger import merge_messages_by_window
from src.processors.path_assembler import assemble_injection_text
from src.services.consumer_resolver import resolve_consumer_id_or_name

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL = 5


class BaseRPABridge(ABC):
    """RPA 桥接器基类"""

    def __init__(
        self,
        name: str,
        poll_interval: int = DEFAULT_POLL_INTERVAL,
        bot_names: list = None,
        consumer_id: str = None,
    ):
        if bot_names is None:
            bot_names = []
        self.name = name
        self.poll_interval = poll_interval
        self.bot_names = bot_names

        # 解析 consumer_id：如果是 name，转换为真实的 consumer_id。
        # DB 不可达等异常时 fast-fail 退出（launchd KeepAlive 自动重拉）：
        # 带未解析名字运行会导致 GatewaySession 查询/回写永久失配
        # （2026-08-26 事故：带病运行 5 周，每条消息新开终端）
        try:
            self.consumer_id = self._resolve_consumer_id(consumer_id, strict=True)
        except Exception:
            logger.critical(
                f"[{self.name}] consumer_id 解析失败(DB 不可达?),fast-fail 退出"
            )
            sys.exit(1)

        self.project_root = Path(
            __file__
        ).parent.parent.parent  # astra_gateway 项目根目录
        self._running = False
        self._lock_fd = None

        self._acquire_singleton_lock()

        self.message_bus = MessageBus()

        # 兼容性设置
        self.message_router = None

        # 只处理启动后收到的新消息
        self.started_at = datetime.now()

        self._processing_messages = set()
        self._alert_cooldowns = {}

        (self.project_root / "logs").mkdir(parents=True, exist_ok=True)

        logger.info(
            f"[{self.name}] RPA Bridge initialized (poll={self.poll_interval}s)"
        )

    # --- 单例锁 ---

    def _acquire_singleton_lock(self) -> None:
        """通过 fcntl.flock 获取排他锁，阻止同一 consumer 启动多个 RPA 进程"""
        lock_dir = self.project_root / "data"
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_path = lock_dir / f"{self.name}_rpa.lock"

        try:
            self._lock_fd = open(lock_path, "w")
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock_fd.write(str(time.time()))
            self._lock_fd.flush()
        except OSError:
            logger.error(
                f"[{self.name}] Another RPA instance is already running. "
                f"Lock file: {lock_path}"
            )
            sys.exit(1)

    # --- 抽象方法：子类必须实现 ---

    @abstractmethod
    def find_target_window(self, session=None) -> dict:
        """查找目标窗口，返回 {'found': bool, ...}

        Args:
            session: GatewaySession 对象（可选），用于会话级别的窗口定位
        """

    @abstractmethod
    def inject_text(self, text: str) -> tuple[bool, str]:
        """向目标窗口注入文本，返回 (success, log_msg)"""

    # --- 公共逻辑 ---

    def _resolve_consumer_id(
        self, consumer_id_or_name: str, strict: bool = False
    ) -> str:
        """将 consumer name 解析为真实 consumer_id。

        委托给 consumer_resolver.resolve_consumer_id_or_name()。

        Args:
            consumer_id_or_name: consumer_id 或 name
            strict: True 时 DB 异常直接抛出（供 __init__ fast-fail）；
                False 时吞掉异常返回原值（兼容既有调用方）

        Returns:
            真实 consumer_id，无法解析时返回原值
        """
        if not consumer_id_or_name:
            return consumer_id_or_name

        try:
            with get_db_session() as db:
                resolved = resolve_consumer_id_or_name(consumer_id_or_name, db)
                if resolved != consumer_id_or_name:
                    logger.info(
                        f"[{self.name}] consumer name '{consumer_id_or_name}' "
                        f"resolved to '{resolved}'"
                    )
                return resolved
        except Exception as e:
            logger.error(
                f"[{self.name}] _resolve_consumer_id failed: {e}",
                exc_info=True,
            )
            if strict:
                raise
            return consumer_id_or_name

    def _get_gateway_session(self, bot_id: str, chat_id: str):
        """查询 GatewaySession 会话信息

        Args:
            bot_id: 机器人 ID
            chat_id: 对话 ID

        Returns:
            GatewaySession ORM 对象（包含 pid, consumer_session_id 等所有字段）
            如果未找到或出错，返回 None
        """
        if not bot_id or not chat_id:
            logger.warning(
                f"[{self.name}] _get_gateway_session: bot_id 或 chat_id 为空"
            )
            return None

        try:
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
                    logger.info(
                        f"[{self.name}] GatewaySession found: "
                        f"session_id={session.session_id}, "
                        f"bot_id={bot_id}, chat_id={chat_id}, "
                        f"pid={session.pid}, consumer_session_id={session.consumer_session_id}"
                    )
                    return session
                else:
                    logger.warning(
                        f"[{self.name}] GatewaySession not found: "
                        f"bot_id={bot_id}, chat_id={chat_id}, consumer_id={self.consumer_id}"
                    )
                    return None
        except Exception as e:
            logger.error(
                f"[{self.name}] _get_gateway_session 查询失败: {e}", exc_info=True
            )
            return None

    def _inject_with_retry(
        self,
        text: str,
        max_retries: int = 1,
        retry_interval: int = 2,
        bot_id: str = None,
        chat_id: str = None,
    ) -> tuple[bool, str]:
        """带重试的注入，失败时最多重试 max_retries 次

        Args:
            text: 要注入的文本
            max_retries: 最大重试次数
            retry_interval: 重试间隔（秒）
            bot_id: 消息的 bot_id（可选，用于会话绑定）
            chat_id: 消息的 chat_id（可选，用于会话绑定）

        Returns:
            (success, log_msg) 元组
        """
        last_log_msg = ""

        # 查询 GatewaySession（仅在有 bot_id 和 chat_id 时）
        session = None
        if bot_id and chat_id:
            session = self._get_gateway_session(bot_id, chat_id)

        for attempt in range(1, max_retries + 1):
            window_info = self.find_target_window(session=session)
            if not window_info.get("found"):
                logger.warning(
                    f"[{self.name}] Target window not found (attempt {attempt}/{max_retries})"
                )
                last_log_msg = "Target window not found"
                if attempt < max_retries:
                    time.sleep(retry_interval)
                continue

            success, log_msg = self.inject_text(text, window_info=window_info)
            if success:
                # 注入成功后，调用子类回调，传递 window_info 避免重新捕获
                if bot_id and chat_id:
                    self.on_injection_success(bot_id, chat_id, window_info=window_info)
                return True, log_msg

            logger.warning(
                f"[{self.name}] Injection failed (attempt {attempt}/{max_retries}): {log_msg}"
            )
            last_log_msg = log_msg
            if attempt < max_retries:
                time.sleep(retry_interval)

        return False, f"All {max_retries} attempts failed: {last_log_msg}"

    def _get_effective_bot_ids(self, db=None) -> list:
        """获取有效的 bot_id 列表

        优先使用构造时传入的 bot_names（向后兼容），
        若为空则通过 BotService 从 bindings 表查询。
        """
        if self.bot_names:
            return self.bot_names

        if not self.consumer_id:
            logger.warning(f"[{self.name}] 无 bot_names 且无 consumer_id，无法过滤消息")
            return []

        try:
            from src.services.bot_service import get_bot_service

            # 如果调用方传入了 db session 则复用，否则新建
            if db is not None:
                svc = get_bot_service(db)
                return svc.get_consumer_bot_ids(self.consumer_id)

            with get_db_session() as _db:
                svc = get_bot_service(_db)
                return svc.get_consumer_bot_ids(self.consumer_id)
        except Exception as e:
            logger.error(f"[{self.name}] BotService 查询 bot_ids 失败: {e}")
            return []

    def refresh_bot_ids(self) -> None:
        """刷新 bot_ids 列表（支持热重载）

        当 ConsumerBotBinding 发生变化时调用此方法，
        确保 RPA 使用最新的 bot 列表。
        """
        with get_db_session() as db:
            new_bot_ids = self._get_effective_bot_ids(db)

            old_count = len(self.bot_names) if self.bot_names else 0
            self.bot_names = new_bot_ids
            new_count = len(self.bot_names)

            logger.info(
                f"[{self.name}] Bot IDs refreshed: {old_count} -> {new_count} bots. "
                f"Current list: {self.bot_names}"
            )

    def on_injection_success(
        self, bot_id: str, chat_id: str, window_info: dict = None
    ) -> None:
        """注入成功回调（子类可选择性实现）

        子类可以覆盖此方法来执行注入成功后的特定逻辑，
        例如捕获并绑定 consumer_session_id。

        默认行为：
        1. 调用子类特定的会话绑定逻辑

        Args:
            bot_id: 当前消息的 bot_id
            chat_id: 当前消息的 chat_id
            window_info: find_target_window() 返回的窗口信息（含 pid/session_id）
        """
        # 基类默认不做任何操作，子类可以覆盖

    def get_unprocessed_messages(self) -> list:
        """获取未处理的消息，返回字典列表。超过10分钟的消息标记为超时跳过。"""
        from src.models.received_message import ReceivedMessage as PGMessage

        try:
            with get_db_session() as db:
                query = db.query(PGMessage).filter(PGMessage.status == "pending")

                # 权限核心：强制执行 bot_id 过滤，防止越权读取
                # 优先使用 bot_names（向后兼容），否则从 BotService 查询
                effective_bot_ids = self._get_effective_bot_ids(db=db)
                if not effective_bot_ids:
                    logger.warning(f"[{self.name}] 无可用 bot_id，跳过消息拉取")
                    return []
                query = query.filter(PGMessage.bot_id.in_(effective_bot_ids))

                messages = query.order_by(PGMessage.created_at.asc()).limit(10).all()

                # 超时阈值：10分钟
                timeout_threshold = datetime.utcnow() - timedelta(minutes=10)

                result = []
                for msg in messages:
                    # 超过10分钟的消息：先推告警卡片到来源会话，再标记超时
                    # （不再静默丢弃 —— 2026-08-24 故障：用户消息丢失且无感知）
                    if msg.created_at and msg.created_at < timeout_threshold:
                        self._notify_timeout(msg)
                        msg.status = "timeout"
                        db.commit()
                        logger.warning(
                            f"[{self.name}] 消息 {msg.message_id} 超过10分钟未处理，标记为超时（已尝试告警）"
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
                            # T301: 添加附件信息
                            "has_attachments": msg.has_attachments or False,
                            "attachments": msg.attachments or [],
                            # Batch 2D: 路由字段
                            "bot_id": msg.bot_id,
                            "sender_id": msg.sender_id,
                            "session_id": getattr(msg, "session_id", None),
                            "parent_id": getattr(msg, "parent_id", None),
                            "chat_type": getattr(msg, "chat_type", None),
                        }
                    )
                return result
        except Exception as e:
            logger.error(f"[{self.name}] Error reading messages: {e}")
            return []

    def get_conversation_context(
        self, chat_id: str = None, thread_id: str = None, limit: int = 50
    ) -> list:
        """
        获取对话上下文（包括发给他的和它回复的内容）
        用于 AI 补全历史
        """

        from src.models.received_message import ReceivedMessage as PGMessage

        try:
            with get_db_session() as db:
                # 权限核心：仅限绑定的 bot_id
                effective_bot_ids = self._get_effective_bot_ids(db=db)
                if not effective_bot_ids:
                    logger.warning(f"[{self.name}] 无可用 bot_id，跳过上下文查询")
                    return []
                query = db.query(PGMessage).filter(
                    PGMessage.bot_id.in_(effective_bot_ids)
                )

                if thread_id:
                    query = query.filter(PGMessage.thread_id == thread_id)
                elif chat_id:
                    query = query.filter(PGMessage.chat_id == chat_id)

                # 获取所有状态（包括 pending 和 completed 的回复）
                messages = (
                    query.order_by(PGMessage.created_at.desc()).limit(limit).all()
                )

                # 翻转回正序返回
                messages.reverse()

                result = []
                for msg in messages:
                    result.append(
                        {
                            "message_id": msg.message_id,
                            "sender": msg.sender_id,
                            "text": msg.content.get("text", ""),
                            "status": msg.status,
                            "timestamp": msg.created_at,
                        }
                    )
                return result
        except Exception as e:
            logger.error(f"[{self.name}] Error reading context: {e}")
            return []

    def mark_as_processed(self, message_id: str) -> bool:
        """标记消息为已处理"""
        from src.models.received_message import ReceivedMessage as PGMessage

        db = None
        try:
            db = get_db_session()
            msg = db.query(PGMessage).filter(PGMessage.message_id == message_id).first()
            if msg:
                msg.status = "completed"
                db.commit()
                db.flush()  # 强制刷新确保写入
                logger.info(f"[{self.name}] Message {message_id} marked as processed")
                return True
            else:
                logger.warning(f"[{self.name}] Message {message_id} not found")
                return False
        except Exception as e:
            if db:
                db.rollback()
            logger.error(f"[{self.name}] Error marking message: {e}")
            return False
        finally:
            if db:
                db.close()

    def diagnose_system_status(self) -> dict:
        """执行系统健康自检，收集数据库连通性、目标窗口状态及输入状态"""
        from src.core.health import check_database

        diagnosis = {
            "db_status": check_database(),
            "window_status": "unknown",
            "input_status": "unknown",
        }

        try:
            win_info = self.find_target_window()
            diagnosis["window_status"] = (
                "found"
                if win_info.get("found")
                else win_info.get("output", "not_found")
            )
        except Exception as e:
            diagnosis["window_status"] = f"error: {e}"

        # 若子类或模块具备输入状态探测能力（如 Antigravity locator）
        try:
            if hasattr(self, "get_input_state"):
                ready, reason = self.get_input_state()
                diagnosis["input_status"] = "ready" if ready else f"busy ({reason})"
            elif self.name == "antigravity_ide":
                from src.processors.antigravity.locator import get_input_state

                ready, reason = get_input_state()
                diagnosis["input_status"] = "ready" if ready else f"busy ({reason})"
        except Exception as e:
            diagnosis["input_status"] = f"error: {e}"

        return diagnosis

    def _notify_timeout(self, msg) -> None:
        """消息超时丢弃前，执行自检并推送告警卡片到来源会话。

        优先通过进程内 SenderService 发送（直接读取 DB 凭证），
        失败时 fallback 到 REST API（需 RPA_ALERT_API_KEY/SECRET）。
        包含同一 chat_id 5 分钟冷却机制，避免批量超时刷屏。
        """
        bot_id = getattr(msg, "bot_id", "") or ""
        chat_id = getattr(msg, "chat_id", "") or ""
        message_id = getattr(msg, "message_id", "?")

        if not (bot_id and chat_id):
            logger.warning(
                f"[{self.name}] 超时告警未发送（目标缺失）："
                f"message_id={message_id}, bot_id={bot_id!r}, chat_id={chat_id!r}"
            )
            return

        # 冷却控制：同一 chat_id 5 分钟内最多推送一次超时告警
        now = time.time()
        if not hasattr(self, "_alert_cooldowns"):
            self._alert_cooldowns = {}

        last_alert = self._alert_cooldowns.get(chat_id, 0)
        if now - last_alert < 300:
            logger.info(
                f"[{self.name}] 来源会话 {chat_id[:12]} 处于告警冷却期 ({int(now - last_alert)}s < 300s)，跳过重复卡片推送"
            )
            return
        self._alert_cooldowns[chat_id] = now

        # 执行自检
        diagnosis = self.diagnose_system_status()
        text_content = ""
        if isinstance(msg.content, dict):
            text_content = str(msg.content.get("text", ""))[:80]
        elif isinstance(msg.content, str):
            text_content = msg.content[:80]

        card_body = (
            f"**⚠️ 消息排队超过 10 分钟未被处理，已标记超时**\n\n"
            f"**消息信息：**\n"
            f"- **Message ID**: `{message_id}`\n"
            f"- **接收时间**: `{getattr(msg, 'created_at', '?')}`\n"
            f"- **消息摘要**: {text_content or '(无文本)'}\n\n"
            f"**系统健康自检诊断：**\n"
            f"- **PostgreSQL 数据库**: `{diagnosis.get('db_status', 'unknown')}`\n"
            f"- **IDE 目标窗口**: `{diagnosis.get('window_status', 'unknown')}`\n"
            f"- **IDE 当前状态**: `{diagnosis.get('input_status', 'unknown')}`\n\n"
            f"> 💡 **排查建议**：若 IDE 显示为 busy，说明 Agent 正在处理前序长任务或未退出执行态；若窗口未找到，请确认对应 IDE 已启动并在前台运行。"
        )

        # 1. 优先尝试进程内 SenderService 发送
        try:
            from src.services.sender_service import get_sender_service

            sender_svc = get_sender_service()
            result = sender_svc.send_card(
                bot_id=bot_id,
                title="⚠️ 消息超时与系统自检报告",
                content=card_body,
                status="carmine",
                chat_id=chat_id,
            )
            if result.success:
                logger.info(
                    f"[{self.name}] 超时自检告警已通过 SenderService 成功推送: {message_id}"
                )
                return
            logger.warning(
                f"[{self.name}] SenderService 推送告警未成功: {result.error_message}，尝试 REST API fallback"
            )
        except Exception as svc_err:
            logger.warning(
                f"[{self.name}] SenderService 直发异常: {svc_err}，尝试 REST API fallback"
            )

        # 2. Fallback: REST API 发送
        api_key = os.environ.get("RPA_ALERT_API_KEY", "")
        api_secret = os.environ.get("RPA_ALERT_API_SECRET", "")
        if not (api_key and api_secret):
            logger.warning(
                f"[{self.name}] REST API 凭证缺失 (RPA_ALERT_API_KEY)，无法通过 HTTP 补充推送"
            )
            return

        payload = {
            "bot_id": bot_id,
            "chat_id": chat_id,
            "message_type": "card",
            "content": {
                "title": "⚠️ 消息超时与系统自检报告",
                "content": card_body,
            },
        }
        try:
            req = urllib.request.Request(
                "http://localhost:8000/api/v1/messages/send",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-API-Key": api_key,
                    "X-API-Secret": api_secret,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            ok = "successfully" in json.dumps(body)
            logger.info(
                f"[{self.name}] 超时告警已通过 REST API 推送: {message_id} ok={ok}"
            )
        except Exception as exc:
            logger.error(
                f"[{self.name}] 超时告警 REST API 推送失败: " f"{message_id} {exc}"
            )

    def _block_message(self, message: dict, message_id: str, reason: str) -> bool:
        """阻断注入：记录失败（走重试/最终 failed），返回 False 供 monitor 退避。

        用于路由字段缺失等数据异常场景 —— 宁可显式失败告警，
        不可静默继续（2026-08-24 故障教训：静默跳过导致回复失联）。
        """
        logger.error(f"[{self.name}] 阻断注入: {reason}")
        failure_ids = message.get("merged_message_ids", []) or [message_id]
        for failed_id in failure_ids:
            if failed_id:
                self.record_processing_failure(failed_id, f"[{self.name}] {reason}")
        return False

    def record_processing_failure(self, message_id: str, error: str) -> bool:
        """记录一次处理失败，达到消息重试上限后停止继续轮询。"""
        from src.models.received_message import ReceivedMessage as PGMessage

        db = None
        try:
            db = get_db_session()
            msg = db.query(PGMessage).filter(PGMessage.message_id == message_id).first()
            if not msg:
                logger.warning(f"[{self.name}] Message {message_id} not found")
                return False

            msg.retry_count = (msg.retry_count or 0) + 1
            msg.error_message = error[:4000]
            max_retries = msg.max_retries or 3
            msg.status = "failed" if msg.retry_count >= max_retries else "pending"
            db.commit()
            logger.warning(
                f"[{self.name}] Message {message_id} failure recorded "
                f"({msg.retry_count}/{max_retries}, status={msg.status})"
            )
            return True
        except Exception as exc:
            if db:
                db.rollback()
            logger.error(f"[{self.name}] Error recording message failure: {exc}")
            return False
        finally:
            if db:
                db.close()

    def clear_processed_messages(self):
        """清理已处理消息：保留最近 30 天（至少 100 条）"""
        try:
            deleted = self.message_bus.cleanup_old_processed(keep_days=30, keep_min=100)
            if deleted > 0:
                logger.info(
                    f"[{self.name}] Cleanup: deleted {deleted} old processed messages"
                )
        except Exception as e:
            logger.error(f"[{self.name}] Error in cleanup: {e}")

    def process_message(self, message: dict) -> bool:
        """
        处理单条消息（支持多模态路由和附件）。
        使用 path_assembler 作为唯一路径文本组装点。
        子类可 override 扩展。
        """
        message_id = message.get("message_id")

        # 去重检查：如果消息正在处理中，跳过
        if message_id in self._processing_messages:
            logger.warning(
                f"[{self.name}] Message {message_id} is already being processed, skipping duplicate"
            )
            return True

        # 添加到处理中集合
        self._processing_messages.add(message_id)

        try:
            text = message.get("text", "").strip()
            has_attachments = message.get("has_attachments", False)
            attachments = message.get("attachments", [])

            # 附件消息可以没有文本内容，跳过空消息检测
            if not text and not has_attachments:
                logger.warning(
                    f"[{self.name}] Empty message {message_id} (no text or attachments), skipping"
                )
                self._mark_all_message_ids(message)
                return True

            # Batch 2E: 构造 MessageContext 用于路由上下文注入
            # 防御（2026-08-24 故障教训）：chat_type 缺失曾静默跳过路由块注入，
            # 导致整回合回复无法路由回飞书（silent_skip_no_target）。
            # 现改为阻断注入 + 显式失败，等待上游数据修复后重试。
            chat_type = message.get("chat_type")
            if not chat_type:
                return self._block_message(
                    message,
                    message_id,
                    f"chat_type 缺失（bot_id={message.get('bot_id')}, "
                    f"chat_id={message.get('chat_id')}），阻断注入防回复失联",
                )

            context = None
            try:
                from src.models.routing import MessageContext

                # chat_type 必须从报文中提取，不允许默认值
                context = MessageContext(
                    chat_id=message.get("chat_id", ""),
                    bot_id=message.get("bot_id", ""),
                    channel_code=1,  # 默认飞书
                    chat_type=chat_type,
                    sender_id=message.get("sender_id"),
                    session_id=message.get("session_id"),
                    message_id=message.get("message_id"),
                    parent_id=message.get("parent_id"),
                )
                logger.info(
                    f"[{self.name}] MessageContext created: bot_id={context.bot_id}, chat_id={context.chat_id}, chat_type={context.chat_type}"
                )
            except Exception as ctx_err:
                logger.warning(
                    f"[{self.name}] MessageContext construction failed: {ctx_err}"
                )

            # 使用 path_assembler 组装最终注入文本（唯一路径组装点）
            inject_text = assemble_injection_text(
                text=text,
                attachments=attachments,
                project_root=self.project_root,
                context=context,
            )

            if not inject_text:
                logger.warning(
                    f"[{self.name}] No injectable content for {message_id}, skipping"
                )
                self._mark_all_message_ids(message)
                return True

            logger.info(
                f"[{self.name}] Processing message {message_id}: {inject_text[:80]}..."
            )

            # 安全红线注入：强制提醒 AI 不允许静默修改代码（放在用户输入后面）
            safety_suffix = "\n\n【!! 核心纪律提醒：排查问题时，不允许修改代码，必须把问题描述、修改方案，飞书发我确认后再执行！！！ !!】\n【!! 警告：所有功能、服务要有验证，不要执行了就报成功，需要确认执行结果 !!】\n【!! 禁止妥协：遇到问题不要绕过或用临时方案凑合，必须把问题描述和解决方案整理出来，通过飞书通知我协商处理 !!】"
            inject_text = f"{inject_text}{safety_suffix}"

            # 防御（2026-08-24 故障教训）：bot_id/chat_id 缺失时 _inject_with_retry
            # 查不到 GatewaySession → session=None → 误开新终端窗口。
            # 现改为阻断注入 + 显式失败，杜绝终端泛滥。
            bot_id = message.get("bot_id")
            chat_id = message.get("chat_id")
            if not bot_id or not chat_id:
                return self._block_message(
                    message,
                    message_id,
                    f"bot_id/chat_id 缺失（bot_id={bot_id!r}, chat_id={chat_id!r}），"
                    f"阻断注入防误开新终端",
                )

            success, log_msg = self._inject_with_retry(
                inject_text, bot_id=bot_id, chat_id=chat_id
            )
            if success:
                logger.info(f"[{self.name}] {log_msg}")

                # 回复推送由 ~/.claude/hooks/transcript_watcher.py 实时完成，
                # 此处不再创建 capture_task。

                self._mark_all_message_ids(message)
                return True
            else:
                logger.error(f"[{self.name}] {log_msg}")
                failure_ids = message.get("merged_message_ids", []) or [message_id]
                for failed_id in failure_ids:
                    if failed_id:
                        self.record_processing_failure(failed_id, log_msg)
                return False
        finally:
            # 清理：无论成功失败，都从处理中集合移除
            self._processing_messages.discard(message_id)

    def _mark_all_message_ids(self, message: dict) -> None:
        """
        标记消息及其合并来源的所有 message_id 为已处理

        合并消息包含 merged_message_ids 字段，需要全部标记。
        """
        # 合并消息：标记所有原始 message_id
        merged_ids = message.get("merged_message_ids", [])
        if merged_ids:
            for mid in merged_ids:
                self.mark_as_processed(mid)
        else:
            # 单条消息
            message_id = message.get("message_id")
            if message_id:
                self.mark_as_processed(message_id)

    def monitor(self):
        """
        主监控循环

        流程：获取消息 -> 10秒窗口合并 -> 逐条处理 -> 清理
        """
        self._running = True
        logger.info(f"[{self.name}] Starting monitor loop...")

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
                        for message in merged:
                            success = self.process_message(message)
                            if success:
                                time.sleep(1.5)
                            else:
                                time.sleep(5)
                                break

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

        self._running = False

    def stop(self):
        """停止监控循环"""
        self._running = False
        logger.info(f"[{self.name}] Stop requested")
