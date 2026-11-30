"""Antigravity 会话创建与飞书路由/Thread 绑定管理服务。

提供单源真相的核心操作供 MCP 工具、CLI 脚本（session_manager.py / switch_mode.py）调用：
1. 发现本机活跃 Antigravity Language Server（复用 antigravity_ls_discovery）；
2. 查询已注册项目并按 projectEnvConfig 创建项目归属会话（非 agentapi new-conversation 裸建）；
3. 原子管理 active_conversation.txt / conversation_aliases.json /
   bot_conversation_map.json / thread_conversation_map.json；
4. 支持一键接管旧会话（takeover）与 P0-P4 路由模拟解析（resolve_route）。
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import unquote, urlparse

logger = logging.getLogger(__name__)

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(DEFAULT_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_PROJECT_ROOT))

from scripts import antigravity_ls_discovery as lsd  # noqa: E402

UUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
MEDIA_WORKORDER_TYPE = "media_workorder"
CHAT_WORKORDER_TYPE = "chat_workorder"
DEFAULT_SOURCE = "CORTEX_TRAJECTORY_SOURCE_INTERACTIVE_CASCADE"
DEFAULT_TRAJECTORY_TYPE = "CORTEX_TRAJECTORY_TYPE_CASCADE"
DEFAULT_LS_TIMEOUT_SECONDS = 10.0


class AntigravitySessionError(RuntimeError):
    """会话管理与路由操作失败异常。"""


@dataclass(frozen=True)
class RoutingPaths:
    """会话与路由配置路径容器（便于测试环境完全隔离注入）。"""

    project_root: Path = DEFAULT_PROJECT_ROOT
    data_dir: Path = DEFAULT_PROJECT_ROOT / "data"
    antigravity_home: Path = Path.home() / ".gemini" / "antigravity"
    agentapi_bin: Path = lsd.AGENTAPI_BIN

    @property
    def active_conv_file(self) -> Path:
        return self.data_dir / "active_conversation.txt"

    @property
    def bot_map_file(self) -> Path:
        return self.data_dir / "bot_conversation_map.json"

    @property
    def aliases_file(self) -> Path:
        return self.data_dir / "conversation_aliases.json"

    @property
    def thread_map_file(self) -> Path:
        return self.data_dir / "thread_conversation_map.json"

    @property
    def summaries_db_file(self) -> Path:
        return self.antigravity_home / "conversation_summaries.db"

    @property
    def brain_dir(self) -> Path:
        return self.antigravity_home / "brain"


DEFAULT_PATHS = RoutingPaths()


def _resolve_paths(paths: Optional[RoutingPaths]) -> RoutingPaths:
    """延迟解析路由路径配置，确保运行时注入或测试替换 DEFAULT_PATHS 可生效。"""
    return DEFAULT_PATHS if paths is None else paths


def is_valid_uuid(value: Optional[str]) -> bool:
    """判断字符串是否为合法 UUID（36 位 8-4-4-4-12 格式）。"""
    return bool(isinstance(value, str) and UUID_PATTERN.match(value.strip()))


def validate_uuid(value: Optional[str], field_name: str = "conversation_id") -> str:
    """校验并返回标准化小写 UUID，非法输入立即 fail-fast。"""
    if not isinstance(value, str) or not UUID_PATTERN.match(value.strip()):
        raise ValueError(f"{field_name} 必须是合法 UUID，收到: {value!r}")
    return value.strip().lower()


def _normalize_str_list(values: Optional[Sequence[Optional[str]]]) -> List[str]:
    """清洗并去重字符串列表（保留原始顺序）。"""
    if not values:
        return []
    result: List[str] = []
    for item in values:
        cleaned = (item or "").strip()
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


@contextmanager
def _file_lock(target_path: Path) -> Iterator[None]:
    """同一目标文件的进程级互斥锁，防止读-改-写竞态覆盖。"""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target_path.parent / f".{target_path.name}.lock"
    with open(lock_path, "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _read_json_dict(path: Path) -> Dict[str, Any]:
    """安全读取 JSON 字典；缺失返回 {}，损坏直接抛错以防覆盖数据。"""
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AntigravitySessionError(
            f"配置文件 JSON 解析失败 ({path}): {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise AntigravitySessionError(f"配置文件根节点必须为 JSON 对象 ({path})")
    return parsed


def _write_text_atomic(path: Path, content: str) -> None:
    """同目录临时文件 + os.replace 原子写入文本。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    """同目录临时文件 + os.replace 原子写入格式化 JSON。"""
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))


def _resolve_alias_or_conv_id(
    target: str, aliases: Dict[str, str]
) -> Tuple[Optional[str], Optional[str]]:
    """将别名或 UUID 解析为 (conv_id, resolved_alias)。"""
    cleaned = (target or "").strip()
    if not cleaned:
        return None, None
    lowered = cleaned.lower()
    if lowered in aliases and is_valid_uuid(aliases[lowered]):
        return aliases[lowered].lower(), lowered
    for alias_key, alias_cid in aliases.items():
        if alias_key.lower() == lowered and is_valid_uuid(alias_cid):
            return alias_cid.lower(), alias_key
    if is_valid_uuid(cleaned):
        norm_cid = cleaned.lower()
        for alias_key, alias_cid in aliases.items():
            if alias_cid.lower() == norm_cid:
                return norm_cid, alias_key
        return norm_cid, norm_cid[:8]
    return None, None


def _pick_probe_conversation_id(paths: RoutingPaths) -> Optional[str]:
    """从现有状态或历史索引挑选可用 UUID 作为 LS 探针会话。"""
    if paths.active_conv_file.exists():
        try:
            active = paths.active_conv_file.read_text(encoding="utf-8").strip()
            if is_valid_uuid(active):
                return active.lower()
        except Exception as exc:
            logger.debug("读取 active_conversation.txt 失败: %s", exc)

    for map_file in (paths.aliases_file, paths.bot_map_file):
        try:
            data = _read_json_dict(map_file)
            for value in data.values():
                if isinstance(value, str) and is_valid_uuid(value):
                    return value.lower()
        except Exception as exc:
            logger.debug("从 %s 读取探针 UUID 失败: %s", map_file, exc)

    if paths.summaries_db_file.exists():
        try:
            conn = sqlite3.connect(str(paths.summaries_db_file), timeout=3.0)
            try:
                row = conn.execute(
                    "SELECT conversation_id FROM conversation_summaries "
                    "WHERE length(conversation_id) = 36 "
                    "ORDER BY last_modified_time DESC LIMIT 1"
                ).fetchone()
                if row and is_valid_uuid(row[0]):
                    return str(row[0]).lower()
            finally:
                conn.close()
        except Exception as exc:
            logger.debug("从 conversation_summaries.db 读取探针 UUID 失败: %s", exc)
    return None


def _probe_list_projects_rpc(port: int, csrf_token: str) -> bool:
    """无已知会话时通过 ListProjects Connect-RPC 探测活跃 LS 端口。"""
    url = (
        f"http://127.0.0.1:{port}"
        "/exa.language_server_pb.LanguageServerService/ListProjects"
    )
    req = urllib.request.Request(
        url,
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "x-codeium-csrf-token": csrf_token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return resp.status == 200 and isinstance(payload, dict)
    except Exception:
        return False


def discover_live_ls_env(paths: Optional[RoutingPaths] = None) -> lsd.LSEnvironment:
    """实时发现活跃 Antigravity Language Server（端口与 CSRF token）。"""
    paths = _resolve_paths(paths)
    probe_conv = _pick_probe_conversation_id(paths)
    if probe_conv:
        env = lsd.discover_ls_env(probe_conv)
        if env is not None:
            return env

    for pid, argv in lsd.find_language_servers():
        csrf = lsd.extract_csrf_token(argv)
        if not csrf:
            continue
        for port in lsd.list_listen_ports(pid):
            if _probe_list_projects_rpc(port, csrf):
                return lsd.LSEnvironment(
                    pid=pid,
                    grpc_port=port,
                    csrf_token=csrf,
                    discovered_at=time.time(),
                )

    raise AntigravitySessionError(
        "未发现运行中的 Antigravity Language Server，请确认 Antigravity 客户端已打开"
    )


def _call_ls_rpc(
    ls_env: lsd.LSEnvironment,
    method: str,
    body: Dict[str, Any],
    timeout: float = DEFAULT_LS_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """调用本地 LanguageServerService Connect-RPC HTTP JSON 接口。"""
    url = (
        f"http://127.0.0.1:{ls_env.grpc_port}"
        f"/exa.language_server_pb.LanguageServerService/{method}"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-codeium-csrf-token": ls_env.csrf_token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw else {}
            if not isinstance(parsed, dict):
                raise AntigravitySessionError(f"LS RPC {method} 返回非对象响应")
            return parsed
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AntigravitySessionError(
            f"LS RPC {method} 调用失败 (HTTP {exc.code}): {detail}"
        ) from exc
    except Exception as exc:
        raise AntigravitySessionError(f"LS RPC {method} 通信异常: {exc}") from exc


def _extract_project_info(project_obj: Dict[str, Any]) -> Dict[str, Any]:
    """规范化 ReadProject 返回的单个项目信息。"""
    resources = (
        project_obj.get("projectResources", {}).get("resources", [])
        if isinstance(project_obj.get("projectResources"), dict)
        else []
    )
    workspace_uris: List[str] = []
    default_branch = ""
    for res in resources:
        if not isinstance(res, dict):
            continue
        git_folder = res.get("gitFolder")
        if isinstance(git_folder, dict):
            uri = (git_folder.get("folderUri") or "").strip()
            if uri and uri not in workspace_uris:
                workspace_uris.append(uri)
            if not default_branch and git_folder.get("defaultBranch"):
                default_branch = str(git_folder["defaultBranch"])
        folder_uri = (res.get("folderUri") or "").strip()
        if folder_uri and folder_uri not in workspace_uris:
            workspace_uris.append(folder_uri)

    return {
        "project_id": str(project_obj.get("id") or ""),
        "name": str(project_obj.get("name") or ""),
        "workspace_uris": workspace_uris,
        "default_branch": default_branch,
        "updated_at": str(project_obj.get("updatedAt") or ""),
        "is_workspace_only": bool(project_obj.get("isWorkspaceOnly", False)),
    }


def list_projects(
    paths: Optional[RoutingPaths] = None,
    ls_env: Optional[lsd.LSEnvironment] = None,
    include_virtual: bool = False,
) -> List[Dict[str, Any]]:
    """列出本机 Antigravity 已注册项目及关联工作区路径。"""
    paths = _resolve_paths(paths)
    env = ls_env or discover_live_ls_env(paths)
    resp = _call_ls_rpc(env, "ListProjects", {})
    project_ids = resp.get("projectIds") or []
    projects: List[Dict[str, Any]] = []
    for pid in project_ids:
        if not isinstance(pid, str):
            continue
        if not include_virtual and pid == "outside-of-project":
            continue
        try:
            detail = _call_ls_rpc(env, "ReadProject", {"id": pid})
        except AntigravitySessionError as exc:
            logger.warning("读取项目 %s 详情失败: %s", pid, exc)
            continue
        proj = detail.get("project")
        if isinstance(proj, dict):
            projects.append(_extract_project_info(proj))
    projects.sort(key=lambda item: (item["name"].lower(), item["project_id"]))
    return projects


def _normalize_uri_or_path(raw: str) -> Tuple[Optional[str], Optional[str]]:
    """将本地目录或 file:// URI 归一化为 (file_uri, resolved_path_str)。"""
    cleaned = (raw or "").strip()
    if not cleaned:
        return None, None
    if cleaned.startswith("file://"):
        parsed = urlparse(cleaned)
        local_path = unquote(parsed.path)
        resolved = Path(local_path).expanduser().resolve()
        return resolved.as_uri(), str(resolved)
    expanded = Path(cleaned).expanduser()
    if cleaned.startswith("/") or cleaned.startswith("~") or expanded.exists():
        resolved = expanded.resolve()
        return resolved.as_uri(), str(resolved)
    return None, None


def resolve_project(
    project_query: str,
    projects: Sequence[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """按 project_id / 名称 / 工作区路径匹配已注册项目，或回退已有本地目录 URI。"""
    query = (project_query or "").strip()
    if not query:
        raise ValueError("project 不能为空")

    query_lower = query.lower()
    for proj in projects:
        if proj.get("project_id", "").lower() == query_lower:
            return proj, None

    name_matches = [
        proj for proj in projects if proj.get("name", "").lower() == query_lower
    ]
    if len(name_matches) == 1:
        return name_matches[0], None
    if len(name_matches) > 1:
        ids = ", ".join(p["project_id"] for p in name_matches)
        raise AntigravitySessionError(
            f"存在多个同名项目 '{query}' ({ids})，请改用 project_id 或完整工作区路径"
        )

    query_uri, query_path = _normalize_uri_or_path(query)
    if query_uri:
        for proj in projects:
            for uri in proj.get("workspace_uris", []):
                proj_uri, _ = _normalize_uri_or_path(uri)
                if proj_uri == query_uri:
                    return proj, None

    basename_matches: List[Dict[str, Any]] = []
    for proj in projects:
        for uri in proj.get("workspace_uris", []):
            _, local_str = _normalize_uri_or_path(uri)
            if local_str and Path(local_str).name.lower() == query_lower:
                basename_matches.append(proj)
                break
    if len(basename_matches) == 1:
        return basename_matches[0], None

    if query_path and Path(query_path).is_dir() and query_uri:
        return None, query_uri

    available = ", ".join(
        f"{p['name']} ({p['project_id']})" for p in projects if p.get("name")
    )
    raise AntigravitySessionError(
        f"未找到匹配的 Antigravity 项目或有效本地目录: {query!r}。"
        f"可用项目: {available or '无'}"
    )


def _send_initial_prompt_via_agentapi(
    ls_env: lsd.LSEnvironment,
    agentapi_bin: Path,
    conv_id: str,
    prompt: str,
    title: str = "",
) -> None:
    """显式传入 initial_prompt 时通过 agentapi send-message 注入首条消息。"""
    if not agentapi_bin.exists():
        raise AntigravitySessionError(f"agentapi 可执行文件不存在: {agentapi_bin}")
    cmd = [str(agentapi_bin), "send-message"]
    if title:
        cmd.append(f"--title={title}")
    cmd.extend([conv_id, prompt])
    clean_env = {
        "HOME": str(Path.home()),
        "PATH": os.environ.get("PATH", lsd._CLEAN_PATH),
        "ANTIGRAVITY_LS_ADDRESS": f"localhost:{ls_env.grpc_port}",
        "ANTIGRAVITY_CSRF_TOKEN": ls_env.csrf_token,
    }
    res = subprocess.run(cmd, env=clean_env, capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise AntigravitySessionError(
            f"agentapi send-message 失败 (code {res.returncode}): {detail}"
        )


def _wait_for_trajectory_summary(
    ls_env: lsd.LSEnvironment,
    conv_id: str,
    timeout_seconds: float = 2.0,
) -> Dict[str, Any]:
    """短暂轮询 GetAllCascadeTrajectories 等待新会话元数据就绪。"""
    deadline = time.monotonic() + timeout_seconds
    latest: Dict[str, Any] = {}
    while True:
        resp = _call_ls_rpc(ls_env, "GetAllCascadeTrajectories", {})
        summaries = resp.get("trajectorySummaries") or {}
        if isinstance(summaries, dict) and isinstance(summaries.get(conv_id), dict):
            latest = summaries[conv_id]
            meta = latest.get("trajectoryMetadata") or {}
            if meta.get("workspaceUris") or time.monotonic() >= deadline:
                return latest
        if time.monotonic() >= deadline:
            return latest
        time.sleep(0.2)


def bind_active_conversation(
    conv_id: str,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """绑定默认活跃兜底会话（data/active_conversation.txt），强制校验 UUID。"""
    paths = _resolve_paths(paths)
    norm_cid = validate_uuid(conv_id, "conversation_id")
    with _file_lock(paths.active_conv_file):
        _write_text_atomic(paths.active_conv_file, norm_cid)
    return {"active_conversation": norm_cid, "file": str(paths.active_conv_file)}


def bind_alias(
    alias: str,
    conv_id: str,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """绑定会话别名（data/conversation_aliases.json）。"""
    paths = _resolve_paths(paths)
    cleaned_alias = (alias or "").strip()
    if not cleaned_alias:
        raise ValueError("alias 不能为空")
    norm_cid = validate_uuid(conv_id, "conversation_id")
    with _file_lock(paths.aliases_file):
        aliases = _read_json_dict(paths.aliases_file)
        aliases[cleaned_alias] = norm_cid
        _write_json_atomic(paths.aliases_file, aliases)
    return {"alias": cleaned_alias, "conversation_id": norm_cid}


def unbind_alias(
    alias: str,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """移除指定会话别名。"""
    paths = _resolve_paths(paths)
    cleaned_alias = (alias or "").strip()
    if not cleaned_alias:
        raise ValueError("alias 不能为空")
    with _file_lock(paths.aliases_file):
        aliases = _read_json_dict(paths.aliases_file)
        removed_cid = aliases.pop(cleaned_alias, None)
        if removed_cid is not None:
            _write_json_atomic(paths.aliases_file, aliases)
    return {
        "alias": cleaned_alias,
        "removed": removed_cid is not None,
        "previous_conversation_id": removed_cid,
    }


def bind_bot(
    bot_id: str,
    conv_id: str,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """绑定 Bot ID 专属会话（data/bot_conversation_map.json）。"""
    paths = _resolve_paths(paths)
    cleaned_bot = (bot_id or "").strip()
    if not cleaned_bot:
        raise ValueError("bot_id 不能为空")
    norm_cid = validate_uuid(conv_id, "conversation_id")
    with _file_lock(paths.bot_map_file):
        bot_map = _read_json_dict(paths.bot_map_file)
        bot_map[cleaned_bot] = norm_cid
        _write_json_atomic(paths.bot_map_file, bot_map)
    return {"bot_id": cleaned_bot, "conversation_id": norm_cid}


def unbind_bot(
    bot_id: str,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """解除 Bot ID 专属会话映射。"""
    paths = _resolve_paths(paths)
    cleaned_bot = (bot_id or "").strip()
    if not cleaned_bot:
        raise ValueError("bot_id 不能为空")
    with _file_lock(paths.bot_map_file):
        bot_map = _read_json_dict(paths.bot_map_file)
        removed_cid = bot_map.pop(cleaned_bot, None)
        if removed_cid is not None:
            _write_json_atomic(paths.bot_map_file, bot_map)
    return {
        "bot_id": cleaned_bot,
        "removed": removed_cid is not None,
        "previous_conversation_id": removed_cid,
    }


def bind_media(
    conv_id: str,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """绑定媒体工单专属会话（同步更新 media/media_worker 别名与 media/media_workorder Bot）。"""
    paths = _resolve_paths(paths)
    norm_cid = validate_uuid(conv_id, "conversation_id")
    with _file_lock(paths.aliases_file):
        aliases = _read_json_dict(paths.aliases_file)
        aliases["media"] = norm_cid
        aliases["media_worker"] = norm_cid
        _write_json_atomic(paths.aliases_file, aliases)
    with _file_lock(paths.bot_map_file):
        bot_map = _read_json_dict(paths.bot_map_file)
        bot_map["media"] = norm_cid
        bot_map["media_workorder"] = norm_cid
        _write_json_atomic(paths.bot_map_file, bot_map)
    return {
        "conversation_id": norm_cid,
        "aliases_updated": ["media", "media_worker"],
        "bots_updated": ["media", "media_workorder"],
    }


def bind_thread(
    thread_id: str,
    target: str,
    *,
    root_id: Optional[str] = None,
    parent_id: Optional[str] = None,
    alias: Optional[str] = None,
    chat_id: str = "",
    bot_id: str = "ops",
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """绑定飞书 Thread ID（root_id / message_id）至 Antigravity 会话（P1 显式绑定）。"""
    paths = _resolve_paths(paths)
    keys = _normalize_str_list([thread_id, root_id, parent_id])
    if not keys:
        raise ValueError("thread_id 不能为空")

    aliases = _read_json_dict(paths.aliases_file)
    conv_id, auto_alias = _resolve_alias_or_conv_id(target, aliases)
    if not conv_id:
        raise ValueError(f"无法将目标解析为有效别名或 UUID: {target!r}")

    resolved_alias = (alias or "").strip() or auto_alias or conv_id[:8]
    entry = {
        "conversation_id": conv_id,
        "alias": resolved_alias,
        "chat_id": (chat_id or "").strip(),
        "bot_id": (bot_id or "ops").strip() or "ops",
        "bound_at": time.time(),
    }

    with _file_lock(paths.thread_map_file):
        thread_map = _read_json_dict(paths.thread_map_file)
        for key in keys:
            thread_map[key] = dict(entry)
        _write_json_atomic(paths.thread_map_file, thread_map)

    return {
        "bound_keys": keys,
        "binding": entry,
    }


def unbind_thread(
    thread_id: str,
    *,
    root_id: Optional[str] = None,
    parent_id: Optional[str] = None,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """解除飞书 Thread ID 的显式会话绑定。"""
    paths = _resolve_paths(paths)
    keys = _normalize_str_list([thread_id, root_id, parent_id])
    if not keys:
        raise ValueError("thread_id 不能为空")

    removed_keys: List[str] = []
    with _file_lock(paths.thread_map_file):
        thread_map = _read_json_dict(paths.thread_map_file)
        for key in keys:
            if key in thread_map:
                del thread_map[key]
                removed_keys.append(key)
        if removed_keys:
            _write_json_atomic(paths.thread_map_file, thread_map)

    return {"removed_keys": removed_keys, "removed": bool(removed_keys)}


def list_threads(
    *,
    conversation_id: Optional[str] = None,
    alias: Optional[str] = None,
    limit: int = 50,
    paths: Optional[RoutingPaths] = None,
) -> List[Dict[str, Any]]:
    """列出 Thread 绑定记录（按 bound_at 倒序，可按会话或别名过滤）。"""
    paths = _resolve_paths(paths)
    target_cid = (
        validate_uuid(conversation_id, "conversation_id") if conversation_id else None
    )
    target_alias = (alias or "").strip().lower() or None

    thread_map = _read_json_dict(paths.thread_map_file)
    items: List[Dict[str, Any]] = []
    for key, info in thread_map.items():
        if not isinstance(info, dict):
            continue
        entry_cid = str(info.get("conversation_id") or "").lower()
        entry_alias = str(info.get("alias") or "")
        if target_cid and entry_cid != target_cid:
            continue
        if target_alias and entry_alias.lower() != target_alias:
            continue
        items.append({"thread_id": key, **info})

    items.sort(key=lambda item: float(item.get("bound_at") or 0.0), reverse=True)
    return items[: max(1, int(limit))]


def takeover_conversation(
    old_conv_id: str,
    new_conv_id: str,
    *,
    include_threads: bool = False,
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """将旧会话名下的别名、Bot 映射与默认活跃兜底（可选含 Thread）整套切换至新会话。"""
    paths = _resolve_paths(paths)
    old_cid = validate_uuid(old_conv_id, "from_conversation_id")
    new_cid = validate_uuid(new_conv_id, "to_conversation_id")
    if old_cid == new_cid:
        raise ValueError("旧会话 ID 与新会话 ID 不能相同")

    migrated_aliases: List[str] = []
    with _file_lock(paths.aliases_file):
        aliases = _read_json_dict(paths.aliases_file)
        for key, value in list(aliases.items()):
            if isinstance(value, str) and value.strip().lower() == old_cid:
                aliases[key] = new_cid
                migrated_aliases.append(key)
        if migrated_aliases:
            _write_json_atomic(paths.aliases_file, aliases)

    migrated_bots: List[str] = []
    with _file_lock(paths.bot_map_file):
        bot_map = _read_json_dict(paths.bot_map_file)
        for key, value in list(bot_map.items()):
            if isinstance(value, str) and value.strip().lower() == old_cid:
                bot_map[key] = new_cid
                migrated_bots.append(key)
        if migrated_bots:
            _write_json_atomic(paths.bot_map_file, bot_map)

    updated_active = False
    with _file_lock(paths.active_conv_file):
        if paths.active_conv_file.exists():
            current = paths.active_conv_file.read_text(encoding="utf-8").strip().lower()
            if current == old_cid:
                _write_text_atomic(paths.active_conv_file, new_cid)
                updated_active = True

    migrated_threads: List[str] = []
    if include_threads:
        with _file_lock(paths.thread_map_file):
            thread_map = _read_json_dict(paths.thread_map_file)
            for key, info in thread_map.items():
                if (
                    isinstance(info, dict)
                    and str(info.get("conversation_id") or "").strip().lower()
                    == old_cid
                ):
                    info["conversation_id"] = new_cid
                    info["bound_at"] = time.time()
                    migrated_threads.append(key)
            if migrated_threads:
                _write_json_atomic(paths.thread_map_file, thread_map)

    return {
        "from_conversation_id": old_cid,
        "to_conversation_id": new_cid,
        "migrated_aliases": migrated_aliases,
        "migrated_bots": migrated_bots,
        "updated_active_conversation": updated_active,
        "migrated_threads": migrated_threads,
    }


def create_conversation(
    project: str,
    *,
    aliases: Optional[Sequence[str]] = None,
    bot_ids: Optional[Sequence[str]] = None,
    thread_ids: Optional[Sequence[str]] = None,
    root_id: Optional[str] = None,
    chat_id: str = "",
    thread_bot_id: str = "ops",
    set_active: bool = False,
    bind_media_workorder: bool = False,
    takeover_from: Optional[str] = None,
    include_threads_on_takeover: bool = False,
    initial_prompt: Optional[str] = None,
    title: str = "",
    update_last_view_time: bool = True,
    paths: Optional[RoutingPaths] = None,
    ls_env: Optional[lsd.LSEnvironment] = None,
) -> Dict[str, Any]:
    """在指定项目下创建 Antigravity 会话，并按需一步完成路由/Thread/接管绑定。"""
    paths = _resolve_paths(paths)
    env = ls_env or discover_live_ls_env(paths)
    projects = list_projects(paths=paths, ls_env=env)
    matched_project, fallback_workspace_uri = resolve_project(project, projects)

    start_payload: Dict[str, Any] = {
        "source": DEFAULT_SOURCE,
        "trajectoryType": DEFAULT_TRAJECTORY_TYPE,
    }
    if matched_project is not None:
        start_payload["projectEnvConfig"] = {
            "projectId": matched_project["project_id"],
            "defaultProjectEnvironment": {},
        }
        binding_mode = "project_env_config"
    else:
        start_payload["workspaceUris"] = [fallback_workspace_uri]
        binding_mode = "workspace_uri"

    start_resp = _call_ls_rpc(env, "StartCascade", start_payload)
    conv_id = validate_uuid(start_resp.get("cascadeId"), "cascadeId")

    if update_last_view_time:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _call_ls_rpc(
            env,
            "UpdateConversationAnnotations",
            {
                "cascadeId": conv_id,
                "annotations": {"lastUserViewTime": now_iso},
                "mergeAnnotations": True,
            },
        )

    prompt_dispatched = False
    if initial_prompt and initial_prompt.strip():
        _send_initial_prompt_via_agentapi(
            env, paths.agentapi_bin, conv_id, initial_prompt.strip(), title=title
        )
        prompt_dispatched = True

    summary = _wait_for_trajectory_summary(env, conv_id)
    traj_meta = summary.get("trajectoryMetadata") or {}
    workspace_uris = (
        traj_meta.get("workspaceUris")
        or start_resp.get("projectEnvInfo", {}).get("workspaceUris")
        or (
            matched_project.get("workspace_uris", [])
            if matched_project is not None
            else [fallback_workspace_uri]
        )
    )

    applied_bindings: Dict[str, Any] = {
        "takeover": None,
        "aliases": [],
        "bots": [],
        "media": None,
        "active": None,
        "threads": [],
    }
    if takeover_from:
        applied_bindings["takeover"] = takeover_conversation(
            takeover_from,
            conv_id,
            include_threads=include_threads_on_takeover,
            paths=paths,
        )

    clean_aliases = _normalize_str_list(aliases)
    for item in clean_aliases:
        applied_bindings["aliases"].append(bind_alias(item, conv_id, paths=paths))

    for item in _normalize_str_list(bot_ids):
        applied_bindings["bots"].append(bind_bot(item, conv_id, paths=paths))

    if bind_media_workorder:
        applied_bindings["media"] = bind_media(conv_id, paths=paths)

    if set_active:
        applied_bindings["active"] = bind_active_conversation(conv_id, paths=paths)

    clean_threads = _normalize_str_list(thread_ids)
    primary_alias = clean_aliases[0] if clean_aliases else None
    if clean_threads or (root_id and root_id.strip()):
        main_tid = clean_threads[0] if clean_threads else str(root_id).strip()
        extra_root = (
            root_id.strip() if root_id and root_id.strip() != main_tid else None
        )
        applied_bindings["threads"].append(
            bind_thread(
                main_tid,
                conv_id,
                root_id=extra_root,
                alias=primary_alias,
                chat_id=chat_id,
                bot_id=thread_bot_id,
                paths=paths,
            )
        )
        for extra_tid in clean_threads[1:]:
            applied_bindings["threads"].append(
                bind_thread(
                    extra_tid,
                    conv_id,
                    alias=primary_alias,
                    chat_id=chat_id,
                    bot_id=thread_bot_id,
                    paths=paths,
                )
            )

    return {
        "conversation_id": conv_id,
        "binding_mode": binding_mode,
        "project_id": traj_meta.get("projectId")
        or (matched_project["project_id"] if matched_project else ""),
        "project_name": matched_project["name"] if matched_project else "",
        "workspace_uris": workspace_uris,
        "status": summary.get("status", "CASCADE_RUN_STATUS_IDLE"),
        "step_count": summary.get("stepCount", 0),
        "initial_prompt_dispatched": prompt_dispatched,
        "brain_dir": str(paths.brain_dir / conv_id),
        "ls_pid": env.pid,
        "ls_port": env.grpc_port,
        "bindings": applied_bindings,
    }


def list_conversations(
    *,
    project: Optional[str] = None,
    limit: int = 30,
    include_subagents: bool = False,
    paths: Optional[RoutingPaths] = None,
    ls_env: Optional[lsd.LSEnvironment] = None,
) -> List[Dict[str, Any]]:
    """列出本地已索引 Antigravity 会话，并附带别名 / Bot / Thread / 活跃兜底关联视图。"""
    paths = _resolve_paths(paths)
    filter_project_id: Optional[str] = None
    filter_workspace_uri: Optional[str] = None
    project_name_by_id: Dict[str, str] = {}

    if ls_env is not None or project:
        try:
            env = ls_env or discover_live_ls_env(paths)
            projects = list_projects(paths=paths, ls_env=env)
            project_name_by_id = {
                p["project_id"]: p["name"] for p in projects if p.get("project_id")
            }
            if project:
                matched, fallback_uri = resolve_project(project, projects)
                if matched is not None:
                    filter_project_id = matched["project_id"]
                elif fallback_uri:
                    filter_workspace_uri = fallback_uri
        except AntigravitySessionError:
            if project and is_valid_uuid(project):
                filter_project_id = project.strip().lower()
            elif project:
                filter_workspace_uri, _ = _normalize_uri_or_path(project)
                if not filter_workspace_uri:
                    raise

    aliases = _read_json_dict(paths.aliases_file)
    bot_map = _read_json_dict(paths.bot_map_file)
    thread_map = _read_json_dict(paths.thread_map_file)
    active_cid = (
        paths.active_conv_file.read_text(encoding="utf-8").strip().lower()
        if paths.active_conv_file.exists()
        else ""
    )

    aliases_by_cid: Dict[str, List[str]] = {}
    for k, v in aliases.items():
        if isinstance(v, str):
            aliases_by_cid.setdefault(v.lower(), []).append(k)

    bots_by_cid: Dict[str, List[str]] = {}
    for k, v in bot_map.items():
        if isinstance(v, str):
            bots_by_cid.setdefault(v.lower(), []).append(k)

    threads_by_cid: Dict[str, int] = {}
    for info in thread_map.values():
        if isinstance(info, dict) and isinstance(info.get("conversation_id"), str):
            cid_key = info["conversation_id"].lower()
            threads_by_cid[cid_key] = threads_by_cid.get(cid_key, 0) + 1

    if not paths.summaries_db_file.exists():
        return []

    clauses: List[str] = []
    params: List[Any] = []
    if not include_subagents:
        clauses.append("parent_conversation_id = ''")
    if filter_project_id:
        clauses.append("project_id = ?")
        params.append(filter_project_id)
    elif filter_workspace_uri:
        clauses.append("workspace_uris LIKE ?")
        params.append(f"%{filter_workspace_uri}%")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        "SELECT conversation_id, title, step_count, last_modified_time, "
        "workspace_uris, status, project_id, parent_conversation_id "
        f"FROM conversation_summaries {where_sql} "
        "ORDER BY CASE WHEN last_modified_time LIKE '0001-%' THEN 1 ELSE 0 END, "
        "last_modified_time DESC LIMIT ?"
    )
    params.append(max(1, int(limit)))

    conn = sqlite3.connect(str(paths.summaries_db_file), timeout=3.0)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    results: List[Dict[str, Any]] = []
    for row in rows:
        cid, title, steps, modified, ws_json, status, pid, parent_cid = row
        try:
            ws_uris = json.loads(ws_json) if ws_json else []
        except Exception:
            ws_uris = [ws_json] if ws_json else []
        cid_lower = str(cid).lower()
        results.append(
            {
                "conversation_id": cid,
                "title": title or "(Untitled Conversation)",
                "step_count": int(steps or 0),
                "last_modified_time": modified,
                "workspace_uris": ws_uris,
                "status": status,
                "project_id": pid,
                "project_name": project_name_by_id.get(pid, ""),
                "parent_conversation_id": parent_cid,
                "aliases": aliases_by_cid.get(cid_lower, []),
                "bots": bots_by_cid.get(cid_lower, []),
                "thread_count": threads_by_cid.get(cid_lower, 0),
                "is_active_fallback": cid_lower == active_cid,
            }
        )
    return results


def resolve_route(
    *,
    bot_id: str = "ops",
    thread_id: Optional[str] = None,
    root_id: Optional[str] = None,
    parent_id: Optional[str] = None,
    message_type: str = "text",
    paths: Optional[RoutingPaths] = None,
) -> Dict[str, Any]:
    """按 antigravity_daemon P0-P4 优先级模拟解析目标会话（离线只读，不查询 PG sent_messages）。"""
    paths = _resolve_paths(paths)
    aliases = _read_json_dict(paths.aliases_file)
    bot_map = _read_json_dict(paths.bot_map_file)
    thread_map = _read_json_dict(paths.thread_map_file)
    active_raw = (
        paths.active_conv_file.read_text(encoding="utf-8").strip()
        if paths.active_conv_file.exists()
        else ""
    )

    if message_type == MEDIA_WORKORDER_TYPE:
        media_conv = (
            aliases.get("media")
            or aliases.get("media_worker")
            or bot_map.get("media")
            or bot_map.get("media_workorder")
        )
        if media_conv:
            return {
                "conversation_id": media_conv,
                "priority": "P0_MEDIA_WORKORDER",
                "reason": "媒体工单专属路由 (media)",
                "alias": "media",
            }
    elif message_type == CHAT_WORKORDER_TYPE:
        chat_conv = (
            aliases.get("chat_workorder")
            or aliases.get("chat")
            or bot_map.get("chat")
            or bot_map.get("chat_workorder")
        )
        if chat_conv:
            return {
                "conversation_id": chat_conv,
                "priority": "P0_CHAT_WORKORDER",
                "reason": "Chat工单专属路由 (chat)",
                "alias": "chat",
            }

    for tid in _normalize_str_list([root_id, parent_id, thread_id]):
        info = thread_map.get(tid)
        if isinstance(info, dict) and info.get("conversation_id"):
            cid = str(info["conversation_id"])
            return {
                "conversation_id": cid,
                "priority": "P1_THREAD_BINDING",
                "reason": f"Thread显式绑定 (thread_id={tid}, alias={info.get('alias', cid[:8])})",
                "alias": info.get("alias"),
                "matched_thread_id": tid,
            }

    bot_conv = bot_map.get(bot_id)
    if bot_conv:
        return {
            "conversation_id": bot_conv,
            "priority": "P3_BOT_MAPPING",
            "reason": f"Bot专属映射 (bot_id={bot_id})",
            "alias": next(
                (
                    k
                    for k, v in aliases.items()
                    if isinstance(v, str) and v.lower() == str(bot_conv).lower()
                ),
                None,
            ),
        }

    return {
        "conversation_id": active_raw or "7a69031d-b5cf-4cc5-ad5b-463c1abf296a",
        "priority": "P4_ACTIVE_FALLBACK",
        "reason": f"当前活跃会话兜底 ({active_raw or '默认兜底'})",
        "active_conversation_valid_uuid": is_valid_uuid(active_raw),
        "note": "未连接 PostgreSQL，若历史消息曾在 sent_messages 登记血缘，Daemon 实际运行时会在 P1 后先匹配 P2。",
    }


def get_routing_status(
    *,
    paths: Optional[RoutingPaths] = None,
    thread_limit: int = 20,
) -> Dict[str, Any]:
    """汇总当前路由配置、Thread 绑定统计及 Daemon 运行状态。"""
    paths = _resolve_paths(paths)
    aliases = _read_json_dict(paths.aliases_file)
    bot_map = _read_json_dict(paths.bot_map_file)
    thread_map = _read_json_dict(paths.thread_map_file)
    active_raw = (
        paths.active_conv_file.read_text(encoding="utf-8").strip()
        if paths.active_conv_file.exists()
        else ""
    )
    daemon_chk = subprocess.run(
        ["pgrep", "-if", "antigravity_daemon.py"], capture_output=True, text=True
    )
    daemon_pids = [
        int(p) for p in daemon_chk.stdout.strip().splitlines() if p.strip().isdigit()
    ]

    return {
        "active_conversation": active_raw,
        "active_conversation_valid_uuid": is_valid_uuid(active_raw),
        "media_conversation": aliases.get("media") or bot_map.get("media") or "",
        "aliases": aliases,
        "bot_conversation_map": bot_map,
        "thread_bindings_total": len(thread_map),
        "recent_thread_bindings": list_threads(limit=thread_limit, paths=paths),
        "daemon_running": bool(daemon_pids),
        "daemon_pids": daemon_pids,
        "files": {
            "active_conversation": str(paths.active_conv_file),
            "conversation_aliases": str(paths.aliases_file),
            "bot_conversation_map": str(paths.bot_map_file),
            "thread_conversation_map": str(paths.thread_map_file),
        },
    }
