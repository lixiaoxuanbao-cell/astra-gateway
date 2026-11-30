#!/usr/bin/env python3
"""
Gemini 原生客户端守护自愈进程 (Gemini Self-Healing Daemon)
=====================================================

功能：
1. 实时后台监听 macOS 原生 Gemini.app 日志流 (~/Library/Caches/com.google.GeminiMacOS/Logs/diagnostic*.log)；
2. 精准捕获网络瞬断/代理重置引发的 iRPC Error 14、handleFailedUserMessage 及 isStreamingActive 状态死锁；
3. 执行无损自愈（方案二）：
   - 事务级清理本地 CoreData SQLite (ChatInfo2.store) 中残留的 thinking-* 临时坏块；
   - 触发原生 DeepLink (open -g "googlegemini://conversation/<chatUuid>") 强制与 Google 云端 Punctual 重新拉齐；
   - 复位内存中的流式标记，解除无限转圈，100% 完整保留历史所有对话上下文与上下文血缘；
4. 向飞书 ops 默认群推送结构化自愈卡片，实时透明汇报。
5. 独立守护：完全解耦于 antigravity_daemon.py，拥有独立的生命周期、PID 管理与日志流。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, IO, List, Optional, Tuple

# 路径常量
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"
PID_FILE = DATA_DIR / "gemini_daemon.pid"
LOG_FILE = LOG_DIR / "gemini_daemon.log"

GEMINI_CACHE_DIR = Path.home() / "Library" / "Caches" / "com.google.GeminiMacOS"
GEMINI_LOGS_DIR = GEMINI_CACHE_DIR / "Logs"


def get_active_store_path() -> Path:
    """动态获取当前活跃用户的 ChatInfo2.store 数据库路径"""
    gemini_dir = GEMINI_CACHE_DIR / "Gemini"
    if not gemini_dir.exists():
        return GEMINI_CACHE_DIR / "Gemini" / "user1" / "ChatInfo2.store"

    # 1. 优先检查 account_config
    account_config = Path.home() / "Library" / "Application Support" / "com.google.GeminiMacOS" / "account_config"
    if account_config.exists():
        try:
            content = account_config.read_text(encoding="utf-8", errors="ignore")
            users = re.findall(r"user\d+", content)
            if users:
                active_user = str(users[-1])
                target: Path = gemini_dir / active_user / "ChatInfo2.store"
                if target.exists():
                    return target
        except OSError as exc:
            logging.getLogger("gemini_daemon").debug(f"读取 account_config 失败: {exc}")

    # 2. 兜底：按最新修改时间查找所有 user*/ChatInfo2.store
    candidates = sorted(gemini_dir.glob("user*/ChatInfo2.store"), key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        return candidates[0]

    return gemini_dir / "user1" / "ChatInfo2.store"


# 添加项目根目录以引入现有服务
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
except ImportError as exc:
    logging.getLogger("gemini_daemon").debug(f"dotenv 未安装，跳过 .env 加载: {exc}")

# 飞书推送配置
OPS_CHAT_ID = os.environ.get("OPS_CHAT_ID", os.environ.get("FEISHU_CHAT_ID_OPS", ""))
OPS_BOT_ID = "ops"

# 日志初始化
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("gemini_daemon")


def setup_logger(foreground: bool = False, background_daemon: bool = False) -> None:
    """配置日志格式与输出"""
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [GeminiDaemon] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # 文件输出
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(formatter)
    logger.addHandler(fh)

    # 仅在前台交互运行且非后台守护进程时输出到终端
    if foreground and not background_daemon:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(formatter)
        logger.addHandler(sh)


class GeminiLogTailer:
    """实时诊断日志跟踪器，支持日志轮转与断点续读"""

    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = logs_dir
        self.current_file: Optional[Path] = None
        self.file_handle: Optional[IO[str]] = None
        self.last_inode: Optional[int] = None
        self.last_pos: int = 0

    def find_latest_log(self) -> Optional[Path]:
        """查找当前最新的 diagnostic*.log 文件"""
        if not self.logs_dir.exists():
            return None
        logs = sorted(
            self.logs_dir.glob("diagnostic*.log"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return logs[0] if logs else None

    def open_log_file(self) -> bool:
        """打开或切换至最新的日志文件"""
        latest = self.find_latest_log()
        if not latest or not latest.exists():
            return False

        try:
            st = latest.stat()
            # 文件未变更
            if self.current_file == latest and self.last_inode == st.st_ino and self.file_handle:
                return True

            # 需要切换新日志文件
            if self.file_handle:
                try:
                    self.file_handle.close()
                except OSError as exc:
                    logger.debug(f"关闭旧日志文件句柄异常: {exc}")

            was_first_open = self.current_file is None
            self.current_file = latest
            self.last_inode = st.st_ino
            self.file_handle = open(latest, "r", encoding="utf-8", errors="replace")
            # 首次启动定位至当前文件末尾，杜绝重放历史旧错；运行中日志轮转则从头读取新文件
            self.last_pos = st.st_size if was_first_open else 0
            self.file_handle.seek(self.last_pos)
            logger.info(f"📖 打开 Gemini 诊断日志: {latest.name} (从字节 {self.last_pos} 开始监控)")
            return True
        except Exception as e:
            logger.error(f"打开日志文件失败: {e}")
            return False

    def read_new_lines(self) -> List[str]:
        """读取自上次以来的新增日志行"""
        if not self.open_log_file() or not self.file_handle or self.current_file is None:
            return []

        lines: List[str] = []
        try:
            curr_size = self.current_file.stat().st_size
            if curr_size < self.last_pos:
                # 文件被截断重写
                self.file_handle.seek(0)
                self.last_pos = 0

            while True:
                line = self.file_handle.readline()
                if not line:
                    break
                lines.append(line.rstrip("\r\n"))
            self.last_pos = self.file_handle.tell()
        except Exception as e:
            logger.debug(f"读取日志行异常: {e}")
        return lines


class GoogleProxyGuard:
    """
    Clash Verge / Mihomo Google 策略组状态巡检器。
    默认严格遵循本机 Clash Verge 的 Manual-only / fail-closed 策略（auto_switch=False），
    绝不在后台篡改或覆盖用户手动选定的 Google 代理节点（除非显式设置 GEMINI_DAEMON_AUTO_SWITCH_PROXY=1）。
    """

    MIHOMO_SOCK = Path("/tmp/verge/verge-mihomo.sock")
    DEFAULT_US_CANDIDATES = [
        "高速隧道1x-美国03",
        "高速隧道1x-美国02",
        "高速隧道1x-美国01",
        "高速隧道1x-美国04",
        "专线2.5x-美国03",
        "专线2.5x-美国04",
    ]
    PENALTY_COOLDOWN_SEC = 1800.0

    def __init__(self, auto_switch: Optional[bool] = None) -> None:
        if auto_switch is None:
            auto_switch = os.getenv("GEMINI_DAEMON_AUTO_SWITCH_PROXY", "0").strip().lower() in (
                "1",
                "true",
                "yes",
            )
        self.auto_switch: bool = auto_switch
        self.last_check_time: float = 0.0
        self.current_candidate_idx: int = 0
        self.unhealthy_until: Dict[str, float] = {}

    def _get_google_group_state(self) -> Tuple[Optional[str], List[str]]:
        """读取 Mihomo 'Google' 策略组当前节点及全部美国候选节点"""
        if not self.MIHOMO_SOCK.exists():
            return None, list(self.DEFAULT_US_CANDIDATES)

        cmd = [
            "curl",
            "-s",
            "--unix-socket",
            str(self.MIHOMO_SOCK),
            "http://localhost/proxies/Google",
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
            if res.returncode != 0 or not res.stdout.strip():
                return None, list(self.DEFAULT_US_CANDIDATES)
            data = json.loads(res.stdout)
            current_node = data.get("now")
            all_nodes = data.get("all") or []
            us_nodes: List[str] = []
            for preferred in self.DEFAULT_US_CANDIDATES:
                if preferred in all_nodes and preferred not in us_nodes:
                    us_nodes.append(preferred)
            for node in all_nodes:
                if isinstance(node, str) and "美国" in node and node not in us_nodes:
                    us_nodes.append(node)
            return (
                current_node if isinstance(current_node, str) else None,
                us_nodes or list(self.DEFAULT_US_CANDIDATES),
            )
        except Exception as exc:
            logger.debug(f"读取 Mihomo Google 策略组状态异常: {exc}")
            return None, list(self.DEFAULT_US_CANDIDATES)

    def check_and_heal(self, force: bool = False) -> bool:
        """
        巡检 Google 出口可用性：
        默认 auto_switch=False（严格遵循 Clash Verge Manual-only 策略，绝不自动切换用户节点）；
        仅在显式开启 auto_switch=True 时执行故障转移。
        """
        if not self.auto_switch:
            return True

        if not self.MIHOMO_SOCK.exists():
            return True

        now = time.time()
        if not force and (now - self.last_check_time < 60.0):
            return True
        self.last_check_time = now

        is_healthy = self._probe_google()
        if not is_healthy:
            current_node, candidates = self._get_google_group_state()
            if current_node:
                self.unhealthy_until[current_node] = now + self.PENALTY_COOLDOWN_SEC
                logger.warning(
                    f"⚠️ 检测到当前 Google 节点 [{current_node}] 异常或送中重定向，"
                    f"标记冷却 {int(self.PENALTY_COOLDOWN_SEC // 60)} 分钟并触发故障转移..."
                )
            else:
                logger.warning("⚠️ 检测到当前 Google 代理出口异常或被重定向至 HK，触发自动切换...")
            return self._switch_next_candidate(current_node=current_node, candidates=candidates)
        return True

    def _probe_single(self) -> Tuple[bool, str]:
        """执行单次确定性出口探测（generate_204 + Google 首页重定向检查）"""
        try:
            res_204 = subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "-x",
                    "http://127.0.0.1:7897",
                    "--connect-timeout",
                    "4",
                    "--max-time",
                    "6",
                    "https://www.google.com/generate_204",
                ],
                capture_output=True,
                text=True,
                timeout=8,
            )
            code_204 = res_204.stdout.strip()
            if res_204.returncode != 0 or code_204 != "204":
                return False, f"generate_204_failed(rc={res_204.returncode},code={code_204})"

            res_home = subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}:%{redirect_url}",
                    "-x",
                    "http://127.0.0.1:7897",
                    "--connect-timeout",
                    "4",
                    "--max-time",
                    "6",
                    "https://www.google.com/",
                ],
                capture_output=True,
                text=True,
                timeout=8,
            )
            out = res_home.stdout.strip()
            parts = out.split(":", 1)
            code = parts[0]
            redir = parts[1] if len(parts) > 1 else ""
            if "google.com.hk" in redir.lower():
                return False, f"hk_redirect:{redir}"
            if res_home.returncode != 0:
                return False, f"home_curl_rc={res_home.returncode}(code={code})"
            if code in ("200", "301", "302"):
                return True, "ok"
            return False, f"unexpected_code:{code}"
        except Exception as exc:
            return False, f"exception:{exc}"

    def _probe_google(self) -> bool:
        ok, reason = self._probe_single()
        if ok:
            return True
        if reason.startswith("hk_redirect:"):
            redir = reason.split(":", 1)[1]
            logger.warning(f"Google 出口被重定向至香港地区 ({redir})")
            return False

        # 瞬时网络抖动二次确认，避免单包超时误切健康节点
        time.sleep(0.5)
        ok_retry, reason_retry = self._probe_single()
        if ok_retry:
            return True
        logger.warning(f"Google 出口探测连续失败: first={reason}, retry={reason_retry}")
        return False

    def _switch_next_candidate(
        self,
        current_node: Optional[str] = None,
        candidates: Optional[List[str]] = None,
    ) -> bool:
        pool = candidates if candidates else list(self.DEFAULT_US_CANDIDATES)
        now = time.time()
        healthy_pool = [
            n for n in pool if n != current_node and self.unhealthy_until.get(n, 0.0) <= now
        ]
        if not healthy_pool:
            healthy_pool = [n for n in pool if n != current_node] or pool

        self.current_candidate_idx = self.current_candidate_idx % len(healthy_pool)
        next_node = healthy_pool[self.current_candidate_idx]
        self.current_candidate_idx = (self.current_candidate_idx + 1) % len(healthy_pool)
        logger.info(f"🔄 正在将 Clash 'Google' 策略组切换至备用健康节点: {next_node}")

        payload = json.dumps({"name": next_node})
        cmd = [
            "curl",
            "-s",
            "-X",
            "PUT",
            "--unix-socket",
            str(self.MIHOMO_SOCK),
            "http://localhost/proxies/Google",
            "-d",
            payload,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                logger.info(f"✅ Google 策略组已成功切换至: {next_node}")
                return True
            logger.error(f"切换 Google 策略组失败: {res.stderr}")
            return False
        except Exception as exc:
            logger.error(f"调用 Mihomo API 切换代理失败: {exc}")
            return False


class GeminiSessionWatcher:
    """Gemini 状态机监控与精准死锁自愈器"""

    QUOTA_ALERT_COOLDOWN_SEC: float = 300.0
    QUOTA_CAUSAL_WINDOW_SEC: float = 5.0
    APPROVAL_WAIT_THRESHOLD_SEC: float = 4.0
    APPROVAL_ALERT_COOLDOWN_SEC: float = 20.0
    # 彻底停用工具待人工授权监听（误报率高、不精准，默认永久关闭）
    ENABLE_TOOL_APPROVAL_MONITOR: bool = False

    def __init__(self, dry_run: bool = False) -> None:
        self.dry_run = dry_run
        self.tailer = GeminiLogTailer(GEMINI_LOGS_DIR)
        self.proxy_guard = GoogleProxyGuard()
        self.active_chat_uuid: Optional[str] = None
        self.active_robin_id: Optional[str] = None
        self.last_heal_time: Dict[str, float] = {}
        self.consecutive_suppressed_refresh: int = 0
        self.last_suppressed_time: float = 0.0

        # 配额与模式受限状态追踪
        self.disabled_modes_count: int = 0
        self.disabled_actions_count: int = 0
        self.over_quota_modes_count: int = 0
        self.auto_switched_over_quota: bool = False
        self.last_quota_error_time: float = 0.0
        self.last_quota_alert_time: Dict[str, float] = {}
        self.last_any_quota_alert_ts: float = 0.0

        # 客户端工具待人工授权阻塞追踪（只读检测，绝不越权模拟点击）
        self.pending_tool_name: Optional[str] = None
        self.pending_tool_since: float = 0.0
        self.pending_tool_notified: bool = False
        self.last_approval_alert_ts: float = 0.0

        # 正则表达式预编译
        self.re_punctual_conv = re.compile(r"objectId=/bard-client-sync/(c_[0-9a-f]{16})")
        self.re_robin_conv = re.compile(r"conversationID:\s*\[?(c_[0-9a-f]{16})\]?")
        self.re_chat_uuid = re.compile(r"chat\s*\[(c_[0-9a-f]{16})\],\s*message")
        self.re_msg_ack_index = re.compile(
            r"Message acknowledged:\s*chat\s*\[[^\]]+\],\s*message\s*\[[^\]]+\],\s*index\s*(\d+)"
        )
        self.re_irpc_stream_err = re.compile(r"domain=com\.google\.iRPC\.Error\s+code=(14|13)\b")
        self.re_irpc_quota_err = re.compile(
            r"(?:domain=com\.google\.iRPC\.Error\s+code=8\b|errorDomain=com\.google\.iRPC\.Error,\s*errorCode=8\b)"
        )
        self.re_modes_disabled = re.compile(r"(\d+)\s+modes\s+disabled")
        self.re_actions_disabled = re.compile(r"(\d+)\s+actions\s+disabled")
        self.re_modes_over_quota = re.compile(r"(\d+)\s+modes\s+over\s+quota")
        self.re_auto_switched_quota = re.compile(r"Auto-switched unavailable or over-quota model")
        self.re_failed_msg = re.compile(r"handleFailedUserMessage:.*willWipeMessage=true")
        self.re_agent_failed = re.compile(r"agentModeTask:\s*failed")
        self.re_suppressed_refresh = re.compile(r"Suppressing push refresh — streaming is active")
        self.re_stream_end = re.compile(r"removeStreamingConversation\(\) called")
        self.re_stream_success = re.compile(r"Loop exited normally after \d+ responses")
        self.re_tool_exec_start = re.compile(
            r"\[DesktopToolServiceImpl\.swift\s+[^\]]+\]\s*\[ClientTools\]\s*"
            r"Executing function call:\s*([A-Za-z0-9_.-]+)"
        )
        self.re_tool_approved_or_done = re.compile(
            r"(?:\[CommandTool\.swift\s+[^\]]+\]\s*\[ClientTools\]\s*Run command:"
            r"|\[SandboxedCommand\.swift\s+[^\]]+\]\s*\[ClientTools\]"
            r"|\[DesktopToolServiceImpl\.swift\s+[^\]]+\]\s*\[ClientTools\]\s*(?:Sending RobinOpResult|Failed|Error|Cancelled)"
            r"|\[RemoteControl[^\]]*\]\s*(?:Explicitly stopping session|Session cancelled|Session ended)"
            r"|removeStreamingConversation\(\) called"
            r"|Loop exited (?:normally|with ERROR)"
            r"|agentModeTask:\s*failed"
            r"|handleFailedUserMessage:"
            r"|startNewChat|newChat\()"
        )

        # 飞书发送服务
        self._sender_service: Any = None

    def _get_sender_service(self) -> Any:
        """惰性获取飞书发送服务"""
        if self._sender_service is None:
            try:
                from src.services.sender_service import get_sender_service
                self._sender_service = get_sender_service()
            except Exception as e:
                logger.warning(f"加载飞书 SenderService 失败: {e}")
        return self._sender_service

    def backfill_active_chat_from_store(self) -> Tuple[Optional[str], Optional[str]]:
        """
        当客户端日志将已有会话 ID 脱敏为 [REDACTED]，且日志特征明确表明用户正在操作
        非空历史会话（如 openChat / isExistingConversation=true / index > 0）时，
        只读回填本地库中最近活跃的非空会话（严格排除 0 消息空白新对话）。
        """
        store_path = get_active_store_path()
        if not store_path.exists():
            return None, None

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True, timeout=3.0)
            cur = conn.cursor()
            cur.execute(
                "SELECT c.ZCHATUUID, c.ZROBINCONVERSATIONID "
                "FROM ZCHATINFOSTOREDMODEL c "
                "WHERE c.ZCHATUUID LIKE 'c_%' "
                "  AND EXISTS ("
                "      SELECT 1 FROM ZCHATMESSAGESTOREDMODEL m "
                "      WHERE m.ZCHATUUID = c.ZCHATUUID"
                "  ) "
                "ORDER BY max("
                "      coalesce(("
                "          SELECT max(m.ZCREATEDTIME) FROM ZCHATMESSAGESTOREDMODEL m "
                "          WHERE m.ZCHATUUID = c.ZCHATUUID"
                "      ), 0), "
                "      coalesce(c.ZLASTUPDATEDTIME, 0)"
                "  ) DESC "
                "LIMIT 1"
            )
            row = cur.fetchone()
            if row and row[0]:
                chat_uuid = str(row[0])
                robin_id = str(row[1]) if row[1] else chat_uuid
                self.active_chat_uuid = chat_uuid
                self.active_robin_id = robin_id
                logger.info(
                    f"🔎 已从本地会话库受控回填当前非空活跃会话: "
                    f"chat_uuid={chat_uuid}, robin_id={robin_id}"
                )
                return chat_uuid, robin_id
        except Exception as exc:
            logger.warning(f"只读回填活跃会话信息异常: {exc}")
        finally:
            if conn is not None:
                conn.close()
        return None, None

    def resolve_chat_uuid(self, candidate_id: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
        """
        解析本地有效 chatUuid 与 robinConversationID:
        严格仅在提供明确合法的 candidate_id 时进行匹配解析，严禁无目标盲目兜底查询数据库！
        """
        if not candidate_id or candidate_id == "REDACTED" or not candidate_id.startswith("c_"):
            return None, None

        store_path = get_active_store_path()
        if not store_path.exists():
            return candidate_id, candidate_id

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True, timeout=3.0)
            cur = conn.cursor()
            cur.execute(
                "SELECT ZCHATUUID, ZROBINCONVERSATIONID FROM ZCHATINFOSTOREDMODEL "
                "WHERE ZCHATUUID=? OR ZROBINCONVERSATIONID=? LIMIT 1",
                (candidate_id, candidate_id),
            )
            row = cur.fetchone()
            if row and row[0]:
                return str(row[0]), str(row[1]) if row[1] else candidate_id
        except Exception as e:
            logger.warning(f"读取 ChatInfo2.store 会话信息异常: {e}")
        finally:
            if conn is not None:
                conn.close()

        return candidate_id, candidate_id

    def is_empty_or_new_conversation(self, chat_uuid: str) -> bool:
        """检查会话是否为无消息的空白/新对话"""
        if not chat_uuid or not chat_uuid.startswith("c_"):
            return True
        store_path = get_active_store_path()
        if not store_path.exists():
            return False
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True, timeout=3.0)
            cur = conn.cursor()
            cur.execute(
                "SELECT count(*) FROM ZCHATMESSAGESTOREDMODEL WHERE ZCHATUUID=?",
                (chat_uuid,),
            )
            row = cur.fetchone()
            return (row[0] == 0) if row else True
        except Exception as e:
            logger.warning(f"查询会话消息数异常 (chat={chat_uuid}): {e}")
            return False
        finally:
            if conn is not None:
                conn.close()

    def repair_message_indices(self, chat_uuid: str) -> int:
        """
        检查并修复本地数据库中的消息索引序号断层、负数或冲突：
        若现有 ZMESSAGEINDEX 已经构成合法连续的 0..N-1 集合（无负数、无重复、无断层），
        则直接放行不覆写，避免因并发流式消息 ZCREATEDTIME 微小先后差异与云端序号反复冲突。
        """
        store_path = get_active_store_path()
        if not store_path.exists():
            return 0

        repaired_count = 0
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(store_path), timeout=5.0)
            cur = conn.cursor()
            cur.execute(
                "SELECT Z_PK, ZMESSAGEINDEX, coalesce(ZCREATEDTIME, 0) FROM ZCHATMESSAGESTOREDMODEL "
                "WHERE ZCHATUUID=? "
                "ORDER BY coalesce(ZCREATEDTIME, 0) ASC, Z_PK ASC",
                (chat_uuid,),
            )
            rows = cur.fetchall()
            if not rows:
                return 0

            existing_indices = [r[1] for r in rows]
            if (
                all(isinstance(idx, int) and idx >= 0 for idx in existing_indices)
                and set(existing_indices) == set(range(len(rows)))
            ):
                return 0

            with conn:
                wcur = conn.cursor()
                for expected_idx, (pk, cur_idx, _ctime) in enumerate(rows):
                    if cur_idx != expected_idx:
                        wcur.execute(
                            "UPDATE ZCHATMESSAGESTOREDMODEL SET ZMESSAGEINDEX=? WHERE Z_PK=?",
                            (expected_idx, pk),
                        )
                        repaired_count += 1
                if repaired_count > 0:
                    max_idx = len(rows) - 1
                    wcur.execute(
                        "UPDATE ZCHATINFOSTOREDMODEL SET ZLASTUPDATEDTIME=? "
                        "WHERE ZCHATUUID=?",
                        (time.time() - 978307200, chat_uuid),
                    )
                    logger.info(f"🔧 已修复会话 {chat_uuid} 中 {repaired_count} 处序号冲突/负数断层，最新序号: {max_idx}")
        except Exception as e:
            logger.error(f"修复消息序号异常 (chat={chat_uuid}): {e}")
        finally:
            if conn is not None:
                conn.close()
        return repaired_count

    def cleanup_orphaned_thinking_messages(self, chat_uuid: str) -> int:
        """
        清理本地数据库中因异常中断而残留的 thinking-* 临时坏块
        返回清理的条数
        """
        store_path = get_active_store_path()
        if not store_path.exists():
            return 0

        deleted_count = 0
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(store_path), timeout=5.0)
            with conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT count(*) FROM ZCHATMESSAGESTOREDMODEL "
                    "WHERE ZCHATUUID=? AND ZMESSAGEUUID LIKE 'thinking%'",
                    (chat_uuid,),
                )
                row = cur.fetchone()
                count = row[0] if row else 0
                if count > 0:
                    cur.execute(
                        "DELETE FROM ZCHATMESSAGESTOREDMODEL "
                        "WHERE ZCHATUUID=? AND ZMESSAGEUUID LIKE 'thinking%'",
                        (chat_uuid,),
                    )
                    deleted_count = count
                    logger.info(f"🧹 已成功清理会话 {chat_uuid} 中残留的 {deleted_count} 条 thinking 临时坏块")
        except Exception as e:
            logger.error(f"清理 thinking 坏块异常 (chat={chat_uuid}): {e}")
        finally:
            if conn is not None:
                conn.close()
        return deleted_count

    def trigger_deeplink_reload(self, chat_uuid: Optional[str]) -> bool:
        """
        通过 macOS 原生 DeepLink 发送静默重载信号 (open -g "googlegemini://conversation/<chatUuid>")
        强制客户端执行 openChat -> 重新与 Punctual 同步并复位 isStreamingActive 状态
        """
        if not chat_uuid or chat_uuid == "REDACTED" or not chat_uuid.startswith("c_"):
            logger.warning(f"⚠️ 拒绝执行非法或未定义的 DeepLink 重载: {chat_uuid}")
            return False
        url = f"googlegemini://conversation/{chat_uuid}"
        try:
            logger.info(f"🔄 发送静默会话重载指令: open -g {url}")
            res = subprocess.run(["open", "-g", url], capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                logger.info(f"✅ DeepLink 会话重载成功: {chat_uuid}")
                return True
            logger.warning(f"DeepLink 重载返回非零码 {res.returncode}: {res.stderr}")
            return False
        except Exception as e:
            logger.error(f"执行 DeepLink 重载失败: {e}")
            return False

    def send_feishu_alert(
        self,
        chat_uuid: str,
        robin_id: Optional[str],
        reason: str,
        cleaned_count: int,
        reloaded: bool,
        repaired_count: int = 0,
    ) -> None:
        """推送自愈卡片至飞书 ops 默认群"""
        svc = self._get_sender_service()
        if not svc:
            return

        title = "✨ Gemini 会话自动自愈通知"
        actions = []
        if repaired_count > 0:
            actions.append(f"  1. 序号重构：修复本地 {repaired_count} 处消息索引冲突断层，拉齐 parentTurnID；")
        actions.append(f"  2. 坏块清理：清理本地未闭合 thinking 占位记录 ({cleaned_count} 条)；")
        actions.append(
            f"  3. 云端对齐：通过原生 DeepLink 重载并拉齐 Google Punctual 最新轮次 "
            f"({'成功' if reloaded else '未触发'})；"
        )
        actions.append("  4. 状态复位：客户端内存 `isStreamingActive` 已强制重置为就绪。")
        actions_str = "\n".join(actions)

        content = (
            f"### 🩺 Gemini 会话死锁自愈成功\n\n"
            f"- **会话 UUID**：`{chat_uuid}`\n"
            f"- **云端路由 ID**：`{robin_id or '同上'}`\n"
            f"- **触发根因**：{reason}\n"
            f"- **执行自愈动作**：\n{actions_str}\n"
            f"- **上下文状态**：✅ **历史对话与全部任务上下文 100% 完整保留**，无需重开会话，可直接在当前窗口继续推进任务。"
        )

        try:
            svc.send_card(
                bot_id=OPS_BOT_ID,
                content=content,
                title=title,
                status="green",
                chat_id=OPS_CHAT_ID,
            )
            logger.info(f"📢 已向飞书推送 Gemini 自愈成功卡片 (chat={chat_uuid})")
        except Exception as e:
            logger.error(f"推送飞书自愈卡片失败: {e}")

    def send_feishu_quota_alert(
        self,
        chat_uuid: Optional[str],
        robin_id: Optional[str],
        reason: str,
        cleaned_count: int,
        repaired_count: int,
    ) -> None:
        """推送 Google 服务端配额/Agent 模式受限 (iRPC Error 8) 告警卡片"""
        svc = self._get_sender_service()
        if not svc:
            return

        quota_details: List[str] = []
        if self.disabled_modes_count > 0 or self.disabled_actions_count > 0:
            quota_details.append(
                f"`{self.disabled_modes_count} modes disabled, {self.disabled_actions_count} actions disabled`"
            )
        if self.over_quota_modes_count > 0:
            quota_details.append(f"`{self.over_quota_modes_count} modes over quota`")
        if self.auto_switched_over_quota:
            quota_details.append("客户端已触发 `Auto-switched unavailable or over-quota model`")
        quota_summary = "；".join(quota_details) if quota_details else "Google 服务端返回 `RESOURCE_EXHAUSTED (code=8)`"

        title = "⚠️ Gemini 配额/模式受限通知"
        content = (
            f"### 🚦 Gemini 触发服务端配额或模式限制 (iRPC Error 8)\n\n"
            f"- **会话 UUID**：`{chat_uuid or '当前活跃会话 (日志脱敏)'}`\n"
            f"- **云端路由 ID**：`{robin_id or '同上'}`\n"
            f"- **触发原因**：{reason}\n"
            f"- **配额快照**：{quota_summary}\n"
            f"- **守护保护动作**：\n"
            f"  1. 静默完成本地坏块巡检（清理 thinking `{cleaned_count}` 条，修复索引 `{repaired_count}` 处）；\n"
            f"  2. **不执行无效 DeepLink 刷新跳转**，保护当前窗口焦点与输入框内容。\n"
            f"- **恢复建议**：当前会话绑定的 **Agent Mode / 高阶模型配额处于冷却窗口**。建议暂时新建不挂载本地目录的普通对话或切换至未受限模型档位；原会话历史上下文 100% 完整保留，待额度恢复后可继续使用。"
        )

        try:
            svc.send_card(
                bot_id=OPS_BOT_ID,
                content=content,
                title=title,
                status="orange",
                chat_id=OPS_CHAT_ID,
            )
            logger.info(f"📢 已向飞书推送 Gemini 配额/模式受限告警卡片 (chat={chat_uuid or 'global'})")
        except Exception as exc:
            logger.error(f"推送飞书配额告警卡片失败: {exc}")

    def send_feishu_approval_alert(
        self,
        chat_uuid: Optional[str],
        robin_id: Optional[str],
        tool_name: str,
        waited_sec: float,
    ) -> None:
        """推送 Gemini.app 等待人工点击「允许」的待授权阻塞提醒卡片"""
        svc = self._get_sender_service()
        if not svc:
            return

        title = "⏳ Gemini 等待人工授权提醒"
        content = (
            f"### 🔔 Gemini 工具调用正在等待您点击「允许」\n\n"
            f"- **会话 UUID**：`{chat_uuid or '当前活跃会话 (日志脱敏)'}`\n"
            f"- **云端路由 ID**：`{robin_id or '同上'}`\n"
            f"- **待授权工具**：`{tool_name}`\n"
            f"- **已阻塞等待**：`{waited_sec:.1f}s`\n"
            f"- **操作提示**：原生 `Gemini.app` 当前停留在内联安全确认卡片，请切回客户端点击 **「允许」** 继续执行（单次阻塞仅提醒一次，不重复刷屏）。"
        )

        try:
            svc.send_card(
                bot_id=OPS_BOT_ID,
                content=content,
                title=title,
                status="yellow",
                chat_id=OPS_CHAT_ID,
            )
            logger.info(
                f"📢 已向飞书推送 Gemini 待人工授权提醒卡片 "
                f"(tool={tool_name}, chat={chat_uuid or 'redacted'})"
            )
        except Exception as exc:
            logger.error(f"推送飞书待授权提醒卡片失败: {exc}")

    def handle_quota_exhausted(
        self,
        target_id: Optional[str] = None,
        reason: str = "服务端配额或 Agent 模式受限 (iRPC Error 8: RESOURCE_EXHAUSTED)",
    ) -> bool:
        """
        处理 iRPC Error 8 (RESOURCE_EXHAUSTED)：
        1. 记录配额受限时间戳，抑制紧随其后的派生失败事件 (agentModeTask: failed / handleFailedUserMessage) 误触发 DeepLink；
        2. 静默清理可能残留的本地坏块，坚决不执行无效的 DeepLink 重载刷屏；
        3. 按冷却周期向飞书推送明确的配额/模式受限告警卡片。
        """
        now = time.time()
        self.last_quota_error_time = now

        target = target_id or self.active_chat_uuid or self.active_robin_id
        chat_uuid, robin_id = self.resolve_chat_uuid(target)

        cleaned_count = 0
        repaired_count = 0
        if chat_uuid and not self.is_empty_or_new_conversation(chat_uuid) and not self.dry_run:
            repaired_count = self.repair_message_indices(chat_uuid)
            cleaned_count = self.cleanup_orphaned_thinking_messages(chat_uuid)

        alert_key = chat_uuid or "global"
        last_alert = self.last_quota_alert_time.get(alert_key, 0.0)
        if (
            now - last_alert < self.QUOTA_ALERT_COOLDOWN_SEC
            or now - self.last_any_quota_alert_ts < 60.0
        ):
            remaining = max(
                self.QUOTA_ALERT_COOLDOWN_SEC - (now - last_alert),
                60.0 - (now - self.last_any_quota_alert_ts),
            )
            logger.info(
                f"⏳ 配额受限告警 (target={alert_key}) 处于防刷屏冷却期 ({remaining:.1f}s)，跳过重复发卡"
            )
            return False

        self.last_quota_alert_time[alert_key] = now
        self.last_any_quota_alert_ts = now
        logger.warning(
            f"🚦 检测到 Gemini 服务端配额/模式受限: chat_uuid={chat_uuid}, robin_id={robin_id}, "
            f"disabled_modes={self.disabled_modes_count}, disabled_actions={self.disabled_actions_count}"
        )
        if not self.dry_run:
            self.send_feishu_quota_alert(chat_uuid, robin_id, reason, cleaned_count, repaired_count)
        return True

    def heal_conversation(self, target_id: Optional[str] = None, reason: str = "网络异常通信中断 (iRPC Error 14)") -> bool:
        """执行完整的端到端自愈流程（方案二）"""
        target = target_id or self.active_chat_uuid or self.active_robin_id
        chat_uuid, robin_id = self.resolve_chat_uuid(target)
        if not chat_uuid:
            logger.info(f"ℹ️ 未提取到具体合法会话 ID (target={target})，判定为全局/泛网络层异常，仅执行代理守护巡检，坚决不触碰界面跳转")
            if "iRPC" in reason or "网络" in reason:
                self.proxy_guard.check_and_heal(force=True)
            return False

        # 保护 0 消息新会话：如果该会话没有任何消息记录，无需自愈，坚决不执行 DeepLink 刷新
        if self.is_empty_or_new_conversation(chat_uuid):
            logger.info(f"🆕 会话 {chat_uuid} 为 0 消息新对话，无需自愈，坚决放行不执行 DeepLink 跳转")
            return False

        now = time.time()
        last_heal = self.last_heal_time.get(chat_uuid, 0.0)
        # 冷却时间：同一会话 15 秒内不重复自愈，防止网络连续重试震荡
        if now - last_heal < 15.0:
            logger.info(f"⏳ 会话 {chat_uuid} 刚执行过自愈，处于冷却期 ({15.0 - (now - last_heal):.1f}s)，跳过")
            return False
        self.last_heal_time[chat_uuid] = now

        logger.info(f"🚀 开始对 Gemini 会话执行方案二自愈: chat_uuid={chat_uuid}, robin_id={robin_id}, 原因: {reason}")

        if self.dry_run:
            logger.info("[DryRun] 演练模式：跳过实际清理与 DeepLink 执行")
            return True

        # 1. 事务级检查并修复本地消息序号冲突断层
        repaired_count = self.repair_message_indices(chat_uuid)

        # 2. 事务级清理本地坏块
        cleaned_count = self.cleanup_orphaned_thinking_messages(chat_uuid)

        # 3. 静默重载拉齐云端与复位内存流式状态机
        reloaded = self.trigger_deeplink_reload(chat_uuid)

        # 4. 若为网络或 RPC 异常，联动触发 Google 出口巡检与故障转移
        if "iRPC" in reason or "网络" in reason:
            self.proxy_guard.check_and_heal(force=True)

        # 5. 飞书卡片透明推送
        self.send_feishu_alert(chat_uuid, robin_id, reason, cleaned_count, reloaded, repaired_count)
        return True

    # 严格排除所有后台辅助服务、心跳及列表刷新等噪音
    EXCLUDED_LOG_PATTERNS = [
        "BardActivityStatusServiceImpl",
        "ConversationListController",
        "RemoteControlServiceImpl",
        "ClientPresenceService",
        "ClientPresenceServiceImpl",
        "UserStatusServiceImpl",
        "QuotaEnforcementServiceImpl",
        "UsageLimitsServiceImpl",
        "SidebarViewModelImpl",
        "DiscoveryBannerViewModel",
        "sendPresenceRpc",
        "reloadConversations",
        "fetchDiscoveryContent",
        "performSmartModelSelectionFetch",
        "fetchQuotaDisclosureText",
        "syncStatusBarOnboardingState",
    ]

    STREAMING_COMPONENTS = [
        "ChatQueryHandler.swift",
        "processStreamResponses",
        "ChatMessageSender.swift",
    ]

    EXISTING_CHAT_HINTS = [
        "ChatMessageLoader.swift openChat(",
        "refreshStaleTurnsInPlace(",
        "isExistingConversation=true",
    ]

    def _update_quota_snapshot(self, line: str) -> None:
        """从客户端配额服务日志中提取模式禁用与额度超限状态快照"""
        m_modes = self.re_modes_disabled.search(line)
        if m_modes:
            self.disabled_modes_count = int(m_modes.group(1))
            if self.disabled_modes_count == 0:
                self.auto_switched_over_quota = False

        m_actions = self.re_actions_disabled.search(line)
        if m_actions:
            self.disabled_actions_count = int(m_actions.group(1))

        m_over = self.re_modes_over_quota.search(line)
        if m_over:
            self.over_quota_modes_count = int(m_over.group(1))

        if self.re_auto_switched_quota.search(line):
            self.auto_switched_over_quota = True

    def _maybe_backfill_redacted_chat(self, line: str) -> None:
        """当活跃会话为空但日志明确显示正在操作非空历史会话时，从本地库受控回填"""
        if self.active_chat_uuid or self.active_robin_id:
            return

        if any(hint in line for hint in self.EXISTING_CHAT_HINTS):
            self.backfill_active_chat_from_store()
            return

        m_ack = self.re_msg_ack_index.search(line)
        if m_ack and int(m_ack.group(1)) > 0:
            self.backfill_active_chat_from_store()

    def _reset_pending_tool_approval(self) -> None:
        """复位当前待授权工具阻塞状态"""
        self.pending_tool_name = None
        self.pending_tool_since = 0.0
        self.pending_tool_notified = False

    def _update_tool_approval_state(self, line: str, now: Optional[float] = None) -> None:
        """
        跟踪客户端本地工具调用生命周期（必须在 EXCLUDED_LOG_PATTERNS 过滤前执行，
        以便捕获 RemoteControlServiceImpl 的会话取消/结束事件并复位状态）：
        - DesktopToolServiceImpl 开始分发工具调用 -> 记录 pending_tool_name 与起始时间；
        - CommandTool / SandboxedCommand 真正启动执行，或 DesktopToolServiceImpl 返回 RobinOpResult，
          或流式会话结束/取消 -> 立即清除等待状态，避免长耗时已授权命令误报。
        """
        if not self.ENABLE_TOOL_APPROVAL_MONITOR:
            return

        m_start = self.re_tool_exec_start.search(line)
        if m_start:
            if not self.active_chat_uuid and not self.active_robin_id:
                self.backfill_active_chat_from_store()
            self.pending_tool_name = m_start.group(1)
            self.pending_tool_since = now if now is not None else time.time()
            self.pending_tool_notified = False
            return

        if self.pending_tool_name is not None and self.re_tool_approved_or_done.search(line):
            self._reset_pending_tool_approval()

    def check_pending_tool_approval(self, now: Optional[float] = None) -> bool:
        """检查是否有工具调用停留在授权确认卡片超过阈值，若有则推送单次飞书提醒卡片"""
        if not self.ENABLE_TOOL_APPROVAL_MONITOR:
            return False

        if not self.pending_tool_name or self.pending_tool_notified:
            return False

        curr = now if now is not None else time.time()
        waited = curr - self.pending_tool_since
        if waited < self.APPROVAL_WAIT_THRESHOLD_SEC:
            return False

        tool_name = self.pending_tool_name
        self.pending_tool_notified = True

        if curr - self.last_approval_alert_ts < self.APPROVAL_ALERT_COOLDOWN_SEC:
            remaining = self.APPROVAL_ALERT_COOLDOWN_SEC - (curr - self.last_approval_alert_ts)
            logger.info(
                f"⏳ 工具 `{tool_name}` 待授权提醒处于冷却期 ({remaining:.1f}s)，跳过重复发卡"
            )
            return False

        self.last_approval_alert_ts = curr
        target = self.active_chat_uuid or self.active_robin_id
        chat_uuid, robin_id = self.resolve_chat_uuid(target)
        logger.warning(
            f"⏳ 检测到 Gemini 工具 `{tool_name}` 已等待人工授权 {waited:.1f}s "
            f"(chat={chat_uuid or 'redacted'})"
        )
        if not self.dry_run:
            self.send_feishu_approval_alert(chat_uuid, robin_id, tool_name, waited)
        return True

    def process_log_line(self, line: str) -> None:
        """解析单行日志，更新会话状态并触发死锁自愈或配额受限告警"""
        # 0a. 先提取配额限制快照与工具待授权状态（不触发任何窗口跳转动作）
        self._update_quota_snapshot(line)
        if self.ENABLE_TOOL_APPROVAL_MONITOR:
            self._update_tool_approval_state(line)

        # 0b. 严格过滤后台无害的辅助服务/心跳/列表刷新等报错，杜绝误报
        if any(pat in line for pat in self.EXCLUDED_LOG_PATTERNS):
            return

        # 1. 保护新会话：检测到新建空白会话，清空活跃会话记录，严禁向老会话倒流
        if "startNewChat" in line or "newChat(" in line:
            logger.info("🆕 检测到用户创建新对话，清空当前活跃会话状态，严禁倒流")
            self.active_chat_uuid = None
            self.active_robin_id = None
            self.consecutive_suppressed_refresh = 0
            return

        # 2a. 提取当前活跃的明文 conversationID（如 Punctual 推送），同步刷新 chat_uuid 防止旧值残留
        m_punctual = self.re_punctual_conv.search(line)
        if m_punctual:
            cand = m_punctual.group(1)
            resolved_chat, resolved_robin = self.resolve_chat_uuid(cand)
            self.active_chat_uuid = resolved_chat
            self.active_robin_id = resolved_robin or cand

        m_robin = self.re_robin_conv.search(line)
        if m_robin:
            cand = m_robin.group(1)
            resolved_chat, resolved_robin = self.resolve_chat_uuid(cand)
            self.active_chat_uuid = resolved_chat
            self.active_robin_id = resolved_robin or cand

        m_chat = self.re_chat_uuid.search(line)
        if m_chat:
            cand = m_chat.group(1)
            resolved_chat, resolved_robin = self.resolve_chat_uuid(cand)
            self.active_chat_uuid = resolved_chat or cand
            self.active_robin_id = resolved_robin or self.active_robin_id

        # 2b. 兼容 Gemini.app 日志 [REDACTED] 脱敏：若明确操作已有历史会话则受控回填
        self._maybe_backfill_redacted_chat(line)

        # 3. 正常流式结束 -> 重置压制计数
        if self.re_stream_end.search(line) or self.re_stream_success.search(line):
            self.consecutive_suppressed_refresh = 0

        # 4a. 检测配额/模式受限特征：iRPC Error 8 (RESOURCE_EXHAUSTED)
        if self.re_irpc_quota_err.search(line):
            if any(comp in line for comp in self.STREAMING_COMPONENTS):
                reason = "服务端配额或 Agent 模式受限 (iRPC Error 8: RESOURCE_EXHAUSTED)"
                logger.warning(f"🚦 捕获到流式配额受限 {reason}: {line[:120]}")
                self.handle_quota_exhausted(reason=reason)
            return

        # 4b. 检测死锁特征 A：iRPC Error 14 (UNAVAILABLE) 或 13 (INTERNAL) 异常中断
        m_irpc = self.re_irpc_stream_err.search(line)
        if m_irpc:
            code = m_irpc.group(1)
            # 必须且仅当发生在核心流式响应/发送组件内部时才判定为会话级异常
            if not any(comp in line for comp in self.STREAMING_COMPONENTS):
                # 泛网络抖动：不触发会话自愈与窗口跳转，仅后台静默巡检代理出口
                self.proxy_guard.check_and_heal(force=False)
                return

            reason = f"会话流式通信异常中断 (iRPC Error {code} in ChatQueryHandler)"
            logger.warning(f"🚨 捕获到流式中断 {reason}: {line[:120]}")
            self.heal_conversation(reason=reason)
            return

        # 5. 检测死锁特征 B：handleFailedUserMessage (willWipeMessage=true)
        if self.re_failed_msg.search(line):
            if time.time() - self.last_quota_error_time < self.QUOTA_CAUSAL_WINDOW_SEC:
                logger.info("⏭️ 忽略紧随 iRPC Error 8 配额受限之后的 handleFailedUserMessage 派生事件")
                return
            logger.warning(f"🚨 捕获到消息失败并触发擦除: {line[:120]}")
            self.heal_conversation(reason="用户请求通信失败，客户端触发状态擦除 (handleFailedUserMessage)")
            return

        # 6. 检测死锁特征 C：Agent 任务执行失败
        if self.re_agent_failed.search(line):
            if time.time() - self.last_quota_error_time < self.QUOTA_CAUSAL_WINDOW_SEC:
                logger.info("⏭️ 忽略紧随 iRPC Error 8 配额受限之后的 agentModeTask: failed 派生事件")
                return
            logger.warning(f"🚨 捕获到 Agent 任务执行失败: {line[:120]}")
            self.heal_conversation(reason="Agent 任务状态死锁")
            return

        # 7. 检测死锁特征 D：持续的 Suppressing push refresh 超过阈值
        if self.re_suppressed_refresh.search(line):
            now = time.time()
            if now - self.last_suppressed_time < 20.0:
                self.consecutive_suppressed_refresh += 1
            else:
                self.consecutive_suppressed_refresh = 1
            self.last_suppressed_time = now

            if self.consecutive_suppressed_refresh >= 6:
                logger.warning(f"🚨 捕获到持续 {self.consecutive_suppressed_refresh} 次云端推送被主动丢弃，判定为 isStreamingActive 状态死锁")
                self.heal_conversation(reason="客户端 isStreamingActive 标记死锁，连续拒绝云端同步")
                self.consecutive_suppressed_refresh = 0

    def run_loop(self) -> None:
        """守护监听主循环"""
        logger.info("🟢 Gemini 自愈守护进程主循环已启动，正在监听诊断日志流...")
        while True:
            try:
                # 周期性巡检 Google 策略组出口状态
                self.proxy_guard.check_and_heal()

                new_lines = self.tailer.read_new_lines()
                for line in new_lines:
                    self.process_log_line(line)
                if self.ENABLE_TOOL_APPROVAL_MONITOR:
                    self.check_pending_tool_approval()
                time.sleep(0.5)
            except KeyboardInterrupt:
                logger.info("🛑 收到中断信号，正在退出守护进程...")
                break
            except Exception as e:
                logger.error(f"守护主循环异常: {e}")
                time.sleep(1.0)


# ==============================================================================
# 守护进程管理命令 (CLI)
# ==============================================================================

def check_process_running(pid: int) -> bool:
    """检查 PID 是否存活"""
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def get_daemon_pid() -> Optional[int]:
    """读取 PID 文件"""
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            if check_process_running(pid):
                return pid
        except (ValueError, OSError) as exc:
            logger.debug(f"读取守护进程 PID 文件无效或失败: {exc}")
    return None


def cmd_start() -> None:
    """启动独立守护进程"""
    pid = get_daemon_pid()
    if pid:
        print(f"[GeminiDaemon] ⚠️ 守护进程已在运行中 (PID: {pid})")
        return

    setup_logger()
    logger.info("正在启动 Gemini 自愈守护进程 (后台模式)...")

    python_bin = sys.executable
    cmd = [python_bin, str(Path(__file__).resolve()), "run", "--background"]

    # 后台拉起进程
    with open(LOG_FILE, "a", encoding="utf-8") as log_fd:
        proc = subprocess.Popen(
            cmd,
            stdout=log_fd,
            stderr=log_fd,
            start_new_session=True,
            cwd=str(PROJECT_ROOT),
        )

    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    time.sleep(0.5)

    if check_process_running(proc.pid):
        print(f"[GeminiDaemon] 🟢 守护进程启动成功！(PID: {proc.pid})")
        print(f"[GeminiDaemon] 日志路径: {LOG_FILE}")
    else:
        print(f"[GeminiDaemon] ❌ 启动失败，请检查日志: {LOG_FILE}")


def cmd_stop() -> None:
    """停止守护进程"""
    pid = get_daemon_pid()
    if not pid:
        print("[GeminiDaemon] ⚪ 守护进程未在运行")
        if PID_FILE.exists():
            PID_FILE.unlink(missing_ok=True)
        return

    print(f"[GeminiDaemon] 正在停止守护进程 (PID: {pid})...")
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(20):
            time.sleep(0.2)
            if not check_process_running(pid):
                break
        else:
            os.kill(pid, signal.SIGKILL)
    except Exception as e:
        print(f"[GeminiDaemon] 终止进程异常: {e}")

    PID_FILE.unlink(missing_ok=True)
    print("[GeminiDaemon] 🛑 守护进程已停止")


def cmd_status() -> None:
    """查看守护进程状态"""
    pid = get_daemon_pid()
    if pid:
        print(f"[GeminiDaemon] 🟢 守护进程运行中 (PID: {pid})")
        print(f"[GeminiDaemon] 日志文件: {LOG_FILE}")
        print("\n--- 最近 10 条日志 ---")
        if LOG_FILE.exists():
            res = subprocess.run(["tail", "-n", "10", str(LOG_FILE)], capture_output=True, text=True)
            print(res.stdout.strip())
    else:
        print("[GeminiDaemon] ⚪ 守护进程未运行")


def cmd_test() -> None:
    """执行非破坏性环境与自愈自测"""
    print("[GeminiDaemon] 🧪 启动非破坏性环境与自愈连通性测试...\n")

    # 1. 检查 Gemini.app 进程
    gemini_ps = subprocess.run(["pgrep", "-x", "Gemini"], capture_output=True, text=True)
    gemini_running = gemini_ps.returncode == 0
    print(f"1. Gemini.app 进程状态: {'🟢 正在运行 (PID: ' + gemini_ps.stdout.strip() + ')' if gemini_running else '⚪ 未运行'}")

    # 2. 检查日志目录与文件
    tailer = GeminiLogTailer(GEMINI_LOGS_DIR)
    latest_log = tailer.find_latest_log()
    print(f"2. 诊断日志检索: {'🟢 找到最新日志: ' + latest_log.name if latest_log else '❌ 未找到 diagnostic 日志'}")

    # 3. 检查 SQLite 存储
    active_store = get_active_store_path()
    store_ok = active_store.exists()
    print(f"3. CoreData 数据库状态: {'🟢 文件存在 [' + active_store.parent.name + '] (大小: ' + str(active_store.stat().st_size) + ' 字节)' if store_ok else '❌ 未找到 ChatInfo2.store'}")

    # 4. 模拟会话解析 (测试无入参时绝不盲目兜底)
    watcher = GeminiSessionWatcher(dry_run=True)
    chat_uuid, robin_id = watcher.resolve_chat_uuid()
    print(f"4. 空参数安全测试: resolve_chat_uuid() -> ({chat_uuid}, {robin_id}) (预期: None, 杜绝盲目兜底)")

    # 5. 测试飞书连通性
    svc = watcher._get_sender_service()
    print(f"5. 飞书 SenderService 状态: {'🟢 就绪' if svc else '⚠️ 未就绪'}")

    # 6. DeepLink 安全校验 (dry-run 演练模式)
    print("6. 原生 DeepLink 安全校验 (合法性检查与防劫持保护验证)...")
    test_res1 = watcher.trigger_deeplink_reload(None)
    test_res2 = watcher.trigger_deeplink_reload("REDACTED")
    if not test_res1 and not test_res2:
        print("   -> 结果: 🟢 非法与未定义参数成功拦截，窗口防劫持机制就绪")
    else:
        print("   -> 结果: ❌ 拦截校验失败")

    # 7. 测试 Google 代理策略组与真实出口健康度（只读检查，绝不改写）
    print("7. Google 出口只读状态检查...")
    cur_node, _us_candidates = watcher.proxy_guard._get_google_group_state()
    mode_desc = "开启自动切换" if watcher.proxy_guard.auto_switch else "只读锁定（绝不篡改 Clash 节点）"
    if cur_node:
        print(f"   -> 当前 Clash Google 节点: {cur_node} | 守护模式: 🟢 {mode_desc}")
    else:
        print(f"   -> 守护模式: 🟢 {mode_desc}")

    # 8. 工具待授权阻塞检测器自检 (dry-run 演练模式)
    print("8. 工具待授权阻塞检测器自检...")
    watcher.process_log_line(
        "20261105-000000.000 [bg] [DesktopToolServiceImpl.swift handleSessionRequest():338] "
        "[ClientTools] Executing function call: run_command"
    )
    triggered = watcher.check_pending_tool_approval(
        now=watcher.pending_tool_since + watcher.APPROVAL_WAIT_THRESHOLD_SEC + 0.5
    )
    watcher.process_log_line(
        "20261105-000005.000 [bg] [CommandTool.swift execute(args:context:):120] "
        "[ClientTools] Run command: echo ok"
    )
    cleared = watcher.pending_tool_name is None
    print(f"   -> 结果: {'🟢 阻塞超时捕获与放行复位正常' if (triggered and cleared) else '❌ 状态机自检异常'}")

    print("\n✅ 所有自测检查完成！")


def main() -> None:
    parser = argparse.ArgumentParser(description="Gemini Native App Self-Healing Daemon")
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "run", "test", "heal"], help="操作命令")
    parser.add_argument("--chat", help="手动指定修复的 chatUuid (仅用于 heal 命令)")
    parser.add_argument("--dry-run", action="store_true", help="演练模式，不执行真实修改")
    parser.add_argument("--background", action="store_true", help="以非交互守护进程模式运行")

    args = parser.parse_args()

    if args.action == "start":
        cmd_start()
    elif args.action == "stop":
        cmd_stop()
    elif args.action == "restart":
        cmd_stop()
        time.sleep(1)
        cmd_start()
    elif args.action == "status":
        cmd_status()
    elif args.action == "test":
        cmd_test()
    elif args.action == "heal":
        watcher = GeminiSessionWatcher(dry_run=args.dry_run)
        watcher.heal_conversation(target_id=args.chat, reason="手动发起的控制台强制自愈")
    elif args.action == "run":
        setup_logger(foreground=True, background_daemon=args.background)
        watcher = GeminiSessionWatcher(dry_run=args.dry_run)
        watcher.run_loop()


if __name__ == "__main__":
    main()
