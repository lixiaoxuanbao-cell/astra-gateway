#!/usr/bin/env python3
"""
三代通信大一统单指令控制器（Generation 1: RPA vs Generation 2: Relay vs Generation 3: Daemon）

单指令全套闭环：
- python3 switch_mode.py /daemon                  : 启动第三代守护进程（后台监听 + agentapi 原生唤醒 + Thread/Bot 路由，彻底释放终端！）
- python3 switch_mode.py /relay [timeout=3600]    : 启动第二代阻塞监听（长轮询任务完成唤醒，密集交互备用）
- python3 switch_mode.py /rpa                     : 启动第一代 RPA 守护服务（launchd 常驻，闲时离线节能）
- python3 switch_mode.py /bind <conversation_id>  : 绑定当前默认兜底会话 ID
- python3 switch_mode.py status                   : 实时查看当前模式与三代进程运行矩阵
"""

import os
import sys
import time
import json
import argparse
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.services import antigravity_session_service as session_svc  # noqa: E402
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"
SERVICE_PLIST = Path.home() / "Library/LaunchAgents/com.astra.gateway.antigravity-rpa.plist"
SERVICE_NAME = "com.astra.gateway.antigravity-rpa"
STATE_FILE = DATA_DIR / "current_mode.txt"
ACTIVE_CONV_FILE = DATA_DIR / "active_conversation.txt"
DAEMON_PID_FILE = DATA_DIR / "antigravity_daemon.pid"
DAEMON_SCRIPT = PROJECT_ROOT / "scripts" / "antigravity_daemon.py"
PYTHON_BIN = PROJECT_ROOT / ".venv" / "bin" / "python"
if not PYTHON_BIN.exists():
    PYTHON_BIN = Path(sys.executable)

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
)


# ==============================================================================
# 第一代体系：RPA (launchd + macOS 原生按键模拟)
# ==============================================================================

def check_rpa_process() -> tuple[bool, str]:
    """检测 Antigravity RPA 进程是否存活"""
    chk = subprocess.run(["pgrep", "-if", "Python.*-m antigravity"], capture_output=True, text=True)
    running = (chk.returncode == 0 and len(chk.stdout.strip()) > 0)
    pids = chk.stdout.strip().replace("\n", ", ") if running else ""
    return running, pids


def heal_and_start_rpa(max_retries: int = 5) -> tuple[bool, str]:
    """强力自愈式拉起 RPA 守护进程，失败立即重试直至探针确认存活"""
    subprocess.run(["pkill", "-9", "-if", "Python.*-m antigravity"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lock_file = DATA_DIR / "antigravity_ide_rpa.lock"
    if lock_file.exists():
        try:
            lock_file.unlink(missing_ok=True)
        except Exception:
            pass

    for attempt in range(1, max_retries + 1):
        print(f"[ModeSwitch] 正在拉起 RPA 守护服务 (第 {attempt}/{max_retries} 次尝试)...")
        if SERVICE_PLIST.exists():
            subprocess.run(["launchctl", "unload", "-w", str(SERVICE_PLIST)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.3)
            subprocess.run(["launchctl", "load", "-w", str(SERVICE_PLIST)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["launchctl", "start", SERVICE_NAME], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        time.sleep(1.5)
        running, pids = check_rpa_process()
        if running:
            print(f"[ModeSwitch] ✓ RPA 守护服务启动成功并已确认存活！PID: {pids}")
            return True, pids

        wrapper_sh = PROJECT_ROOT / "scripts" / "launchd" / "run_rpa_antigravity.sh"
        if wrapper_sh.exists() and os.access(wrapper_sh, os.X_OK):
            print(f"[ModeSwitch] launchd 探针未响应，尝试独立包装脚本双保险拉起...")
            subprocess.Popen(["/bin/bash", str(wrapper_sh)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            time.sleep(1.5)
            running, pids = check_rpa_process()
            if running:
                print(f"[ModeSwitch] ✓ 双保险拉起成功并已确认存活！PID: {pids}")
                return True, pids

        time.sleep(1.0)

    print(f"[ModeSwitch] ❌ 重试 {max_retries} 次后仍未探测到存活 RPA 进程！")
    return False, ""


def stop_rpa():
    """终止 RPA 相关进程与 launchd 任务"""
    if SERVICE_PLIST.exists():
        subprocess.run(["launchctl", "unload", "-w", str(SERVICE_PLIST)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-9", "-if", "Python.*-m antigravity"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ==============================================================================
# 第二代体系：Relay (阻塞式长轮询监听)
# ==============================================================================

def poll_relay_messages(timeout: int = 3600):
    """直接执行 Relay 阻塞长轮询监听，捕获 pending 消息并输出 JSON"""
    import psycopg2

    start = time.time()
    try:
        conn = psycopg2.connect(DATABASE_URL)
        cur = conn.cursor()

        cur.execute("SELECT consumer_id FROM consumers WHERE name = 'antigravity' OR consumer_id = 'antigravity'")
        c_rows = cur.fetchall()
        extra_cid = os.environ.get("ANTIGRAVITY_CONSUMER_ID", "").strip()
        target_cids = list(set([r[0] for r in c_rows] + ["antigravity"] + ([extra_cid] if extra_cid else [])))

        found_events = []
        while time.time() - start < timeout:
            cur.execute("""
                SELECT id, message_id, bot_id, message_type, content, sender_id, chat_id, created_at
                FROM received_messages
                WHERE (consumer_id = ANY(%s) OR bot_id = 'ops') AND status = 'pending'
                ORDER BY created_at ASC
                LIMIT 5
            """, (target_cids,))
            rows = cur.fetchall()
            if rows:
                ids = [r[0] for r in rows]
                cur.execute("UPDATE received_messages SET status = 'completed' WHERE id = ANY(%s)", (ids,))
                conn.commit()
                for r in rows:
                    content_val = r[4]
                    text = ""
                    if isinstance(content_val, dict):
                        text = content_val.get("text", "")
                    elif isinstance(content_val, str):
                        try:
                            parsed = json.loads(content_val)
                            text = parsed.get("text", "") if isinstance(parsed, dict) else content_val
                        except Exception:
                            text = content_val

                    found_events.append({
                        "message_id": r[1],
                        "bot_id": r[2],
                        "message_type": r[3],
                        "content": content_val,
                        "text": text,
                        "sender_id": r[5],
                        "chat_id": r[6],
                        "created_at": str(r[7])
                    })
                break
            time.sleep(0.3)

        conn.close()
        result = {
            "success": True,
            "has_events": len(found_events) > 0,
            "events": found_events,
            "count": len(found_events)
        }
        print(json.dumps(result, ensure_ascii=False))
        return result
    except Exception as e:
        res = {"success": False, "error": str(e), "events": []}
        print(json.dumps(res, ensure_ascii=False))
        return res


def stop_relay():
    """终止 Relay 监听进程"""
    subprocess.run(["pkill", "-f", "relay_listen_poll.py"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-f", "relay_daemon.py"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-f", "switch_mode.py /relay"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ==============================================================================
# 第三代体系：Daemon (独立守护进程 + agentapi 原生 IPC 唤醒)
# ==============================================================================

def check_daemon_process() -> tuple[bool, str]:
    """检测 Antigravity 第三代 Daemon 进程是否存活"""
    chk = subprocess.run(["pgrep", "-if", "antigravity_daemon.py"], capture_output=True, text=True)
    running = (chk.returncode == 0 and len(chk.stdout.strip()) > 0)
    pids = chk.stdout.strip().replace("\n", ", ") if running else ""
    return running, pids


def start_daemon() -> tuple[bool, str]:
    """后台拉起第三代 Antigravity 守护进程"""
    stop_daemon()
    log_file = open(LOG_DIR / "antigravity_daemon.log", "a", encoding="utf-8")
    proc = subprocess.Popen(
        [str(PYTHON_BIN), str(DAEMON_SCRIPT)],
        stdout=log_file,
        stderr=log_file,
        start_new_session=True
    )
    time.sleep(1.0)
    running, pids = check_daemon_process()
    if running:
        print(f"[ModeSwitch] ✓ 第三代 Daemon 守护进程已成功在后台运行！PID: {pids}")
        return True, pids
    else:
        print(f"[ModeSwitch] ❌ 第三代 Daemon 守护进程启动异常，请检查日志 {LOG_DIR}/antigravity_daemon.log")
        return False, ""


def stop_daemon():
    """停止第三代 Daemon 进程"""
    subprocess.run(["pkill", "-f", "antigravity_daemon.py"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if DAEMON_PID_FILE.exists():
        try:
            pid = int(DAEMON_PID_FILE.read_text().strip())
            os.kill(pid, 9)
        except Exception:
            pass
        try:
            DAEMON_PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass


# ==============================================================================
# 总控切换逻辑
# ==============================================================================

def set_mode(mode: str, timeout: int = 3600, wait_for_events: bool = True):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    mode = mode.lower().strip().lstrip("/")

    if mode in ["daemon", "direct", "g3", "开启daemon"]:
        # 1. 终止 RPA 和 Relay
        stop_rpa()
        stop_relay()
        # 2. 启动 Daemon
        ok, pids = start_daemon()
        if ok:
            STATE_FILE.write_text("daemon")
            print("[ModeSwitch] ✓ 已切换为第三代 Daemon 模式 (agentapi 原生唤醒 + 释放终端)")
            return True
        return False

    elif mode in ["relay", "open_relay", "开启relay"]:
        # 1. 终止 RPA 和 Daemon
        stop_rpa()
        stop_daemon()
        STATE_FILE.write_text("relay")

        if wait_for_events:
            return poll_relay_messages(timeout=timeout)
        else:
            print("[ModeSwitch] ✓ 已切换为第二代 Relay 模式 (无等待模式)")
            return True

    elif mode in ["rpa", "rap", "close_relay", "关闭relay"]:
        # 1. 终止 Relay 和 Daemon
        stop_relay()
        stop_daemon()
        # 2. 拉起 RPA
        ok, pids = heal_and_start_rpa(max_retries=5)
        if ok:
            STATE_FILE.write_text("rpa")
            print(f"[ModeSwitch] ✓ 已切换为第一代 RPA 模式 (PID: {pids})")
            return True
        return False

    elif mode.startswith("bind"):
        print("[ModeSwitch] 请使用 switch_mode.py /bind <conversation_id>")
        return False
    else:
        print(f"[ModeSwitch] 未知模式: {mode}")
        return False


def bind_conversation(conv_id: str):
    """绑定默认活跃会话 ID"""
    res = session_svc.bind_active_conversation(conv_id, paths=session_svc.RoutingPaths(project_root=PROJECT_ROOT, data_dir=DATA_DIR))
    print(f"[ModeSwitch] ✓ 默认活跃会话已成功绑定至: {res['active_conversation']}")


def bind_bot(bot_id: str, conv_id: str):
    """绑定 Bot 专属映射会话 ID (机器人即消费者模式)"""
    res = session_svc.bind_bot(bot_id, conv_id, paths=session_svc.RoutingPaths(project_root=PROJECT_ROOT, data_dir=DATA_DIR))
    print(f"[ModeSwitch] ✓ Bot 专属绑定成功: [{res['bot_id']}] -> {res['conversation_id']}")


def bind_media(conv_id: str):
    """绑定媒体工单专属处理会话 ID"""
    res = session_svc.bind_media(conv_id, paths=session_svc.RoutingPaths(project_root=PROJECT_ROOT, data_dir=DATA_DIR))
    print(f"[ModeSwitch] ✓ Bot 专属绑定成功: [media] -> {res['conversation_id']}")
    print(f"[ModeSwitch] ✓ Bot 专属绑定成功: [media_workorder] -> {res['conversation_id']}")
    print(f"[ModeSwitch] ✓ 媒体工单专属处理会话已成功绑定至: {res['conversation_id']}")


def bind_thread(thread_id: str, target: str):
    """绑定飞书 Thread ID 与 Antigravity 会话（或已注册别名）"""
    res = session_svc.bind_thread(thread_id, target, paths=session_svc.RoutingPaths(project_root=PROJECT_ROOT, data_dir=DATA_DIR))
    b = res["binding"]
    print(f"[ModeSwitch] ✓ Thread 绑定成功: [{thread_id}] -> {b['alias']} ({b['conversation_id']})")


def unbind_thread(thread_id: str):
    """解除飞书 Thread ID 与会话的绑定"""
    res = session_svc.unbind_thread(thread_id, paths=session_svc.RoutingPaths(project_root=PROJECT_ROOT, data_dir=DATA_DIR))
    if res["removed"]:
        print(f"[ModeSwitch] ✓ Thread 已解绑: {', '.join(res['removed_keys'])}")
    else:
        print(f"[ModeSwitch] ℹ️ Thread 未存在显式绑定: {thread_id}")


def get_status():
    mode = STATE_FILE.read_text().strip() if STATE_FILE.exists() else "rpa"
    rpa_running, rpa_pids = check_rpa_process()
    chk_relay = subprocess.run(["pgrep", "-if", "switch_mode.py /relay"], capture_output=True, text=True)
    relay_running = (chk_relay.returncode == 0 and len(chk_relay.stdout.strip()) > 0)
    daemon_running, daemon_pids = check_daemon_process()
    active_cid = ACTIVE_CONV_FILE.read_text().strip() if ACTIVE_CONV_FILE.exists() else "未绑定 (默认 7a69031d...)"

    bot_map_file = DATA_DIR / "bot_conversation_map.json"
    thread_map_file = DATA_DIR / "thread_conversation_map.json"
    aliases_file = DATA_DIR / "conversation_aliases.json"

    bot_mappings = {}
    if bot_map_file.exists():
        try:
            bot_mappings = json.loads(bot_map_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    thread_mappings = {}
    if thread_map_file.exists():
        try:
            thread_mappings = json.loads(thread_map_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    aliases = {}
    if aliases_file.exists():
        try:
            aliases = json.loads(aliases_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    print("==================================================")
    print(f"当前生效模式: 【{mode.upper()}】")
    print(f"活跃会话绑定: {active_cid}")
    media_conv = aliases.get("media") or bot_mappings.get("media")
    if media_conv:
        print(f"媒体工单专属: {media_conv} (alias=media)")
    if aliases:
        print("已注册别名: " + ", ".join([f"{k} ({v[:8]}...)" for k, v in aliases.items()]))
    if thread_mappings:
        print("Thread 话题绑定:")
        for t_id, info in thread_mappings.items():
            print(f"  • [{t_id}] -> {info.get('alias')} ({info.get('conversation_id', '')[:8]}...)")
    if bot_mappings:
        print("Bot 专属绑定:")
        for b_id, c_id in bot_mappings.items():
            print(f"  • [{b_id}] -> {c_id}")
    print("--------------------------------------------------")
    print(f"一代 RPA 状态:    {'🟢 运行中 (PID: ' + rpa_pids + ')' if rpa_running else '⚪ 已停止'}")
    print(f"二代 Relay 状态:  {'🟢 运行中 (PID: ' + chk_relay.stdout.strip().replace(chr(10), ', ') + ')' if relay_running else '⚪ 已停止'}")
    print(f"三代 Daemon 状态: {'🟢 运行中 (PID: ' + daemon_pids + ')' if daemon_running else '⚪ 已停止'}")
    print("==================================================")
    return mode


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raw_arg = sys.argv[1].lower().strip().lstrip("-")
        timeout_arg = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 3600
        if raw_arg in ["status", "s"]:
            get_status()
            sys.exit(0)
        elif raw_arg in ["daemon", "/daemon", "g3"]:
            set_mode("daemon")
            sys.exit(0)
        elif raw_arg in ["relay", "/relay", "open_relay"]:
            set_mode("relay", timeout=timeout_arg, wait_for_events=True)
            sys.exit(0)
        elif raw_arg in ["rpa", "/rpa", "rap", "/rap", "close_relay"]:
            set_mode("rpa", wait_for_events=False)
            sys.exit(0)
        elif raw_arg in ["bind", "/bind"] and len(sys.argv) > 2:
            bind_conversation(sys.argv[2])
            sys.exit(0)
        elif raw_arg in ["bind_media", "/bind_media", "media"] and len(sys.argv) > 2:
            bind_media(sys.argv[2])
            sys.exit(0)
        elif raw_arg in ["bind_bot", "/bind_bot"] and len(sys.argv) > 3:
            bind_bot(sys.argv[2], sys.argv[3])
            sys.exit(0)
        elif raw_arg in ["bind_thread", "/bind_thread"] and len(sys.argv) > 3:
            bind_thread(sys.argv[2], sys.argv[3])
            sys.exit(0)
        elif raw_arg in ["unbind_thread", "/unbind_thread"] and len(sys.argv) > 2:
            unbind_thread(sys.argv[2])
            sys.exit(0)

    get_status()
