---
title: macOS 恢复出厂后重建 Astra Gateway 双向通讯指引
type: ops
status: active
version: "2.0"
created: 2026-08-22
updated: 2026-08-23
owner: astra
project: astra_gateway
---

# macOS 恢复出厂后重建 Astra Gateway 双向通讯指引

> 本文是仓库内的运维镜像；恢复 agent 的入口和迁移复盘以备份包中的
> `AGENT_RECOVERY_GUIDE.md`、`MIGRATION_POSTMORTEM_20260823.md` 为准。
>
> 本机实际架构：PostgreSQL、Redis、Gateway API、WebSocket 在 Docker；Claude 和
> Antigravity RPA 在 macOS 宿主机。不要同时用 LaunchAgent 和项目脚本启动同一个 RPA。

## 1. 恢复原则

- 先安装并验证 Claude Code、Antigravity、Docker、Node、Homebrew Python 3.11、uv，
  再恢复 settings/rules/agents/skills/memory。
- 使用 `$HOME/Astra/astra_gateway`，不复制旧快照中的 `/path/to` 路径。
- PostgreSQL 和 Redis 不在宿主机单独安装，统一由 `docker compose` 管理。
- GitHub 网页/连接器授权不等于本机 `gh` 登录；必须单独检查 `gh auth status`。
- Antigravity RPA 与 Claude hook 无关；不恢复或启动 `capture_task`/ReplyCaptureService。

## 2. 变量与基础依赖

```bash
export BK="$HOME/backup/astra_factory_reset_20260822"
export ROOT="$HOME/Astra/astra_gateway"
cd "$ROOT"

brew install gh git jq node uv python@3.11
brew install --cask docker
npm install -g @anthropic-ai/claude-code
```

如果下载受限，先按备份包 `clash_verge/README_恢复说明.md` 恢复代理；不要把代理
配置或订阅凭证提交到仓库。

## 3. 私有仓库和 Python

```bash
gh auth status
# 未登录时由用户在浏览器完成：
gh auth login --hostname github.com --git-protocol https --web
gh auth setup-git

mkdir -p "$HOME/Astra"
gh repo clone <your-org>/astra-gateway "$ROOT"
cd "$ROOT"
git switch develop

cp "$BK/env/astra_gateway.env" .env
chmod 600 .env
if [ ! -x .venv/bin/python ]; then uv venv --python 3.11 .venv; fi
uv pip install --python .venv/bin/python -e ".[dev,macos-rpa]"
```

`.env` 中的 `ENCRYPTION_KEY` 必须与数据库 dump 配对，不能重新生成。不要在终端
输出密钥值；只检查变量是否存在。

## 4. Docker 数据库和 Gateway

宿主机端口约定：PostgreSQL `5433`、Redis `6380`、Gateway API `8000`。

```bash
docker compose up -d postgres redis
docker compose ps
```

只有在新建且确认为空的数据卷中才导入全量 dump：

```bash
gzcat "$BK/db/astra_gateway_full_20260822.sql.gz" \
  | docker exec -i astra_gateway_db psql -U gateway_user -d astra_gateway
```

不要在已有数据卷重复导入；若遇到表已存在，先检查卷和数据，不能未经确认就
执行 `docker compose down -v`。

```bash
docker exec astra_gateway_db psql -U gateway_user -d astra_gateway \
  -c "select name from consumers order by name" \
  -c "select bot_id from bots order by bot_id"
docker compose up -d gateway_api websocket_receiver
curl -fsS http://127.0.0.1:8000/health
```

核心注册应包含 `claude_code`、`antigravity` consumer，以及 `astra`、`ops` bot。

## 5. Claude Code、hooks 和 MCP

Claude Code 至少成功启动一次后，再恢复活动文件：

```bash
mkdir -p "$HOME/.claude"
cp "$BK/claude_dot_claude/settings.json" "$HOME/.claude/settings.json"
cp -R "$BK/claude_dot_claude/hooks" "$HOME/.claude/"
cp -R "$BK/claude_dot_claude/rules" "$HOME/.claude/"
cp -R "$BK/claude_dot_claude/agents" "$HOME/.claude/"
cp -R "$BK/claude_dot_claude/skills" "$HOME/.claude/"
chmod +x "$HOME/.claude/hooks"/*.sh "$HOME/.claude/hooks"/*.py
```

默认不复制 `settings.local.json`、`settings_backups/` 或整个旧的
`claude_home/dot_claude.json`。后者只提取 `mcpServers`，合并到新生成的
`~/.claude.json`，并把项目 MCP 指向：

```json
{
  "type": "stdio",
  "command": "/绝对路径/Astra/astra_gateway/start_mcp.sh",
  "args": [],
  "cwd": "/绝对路径/Astra/astra_gateway",
  "env": {"PYTHONPATH": "/绝对路径/Astra/astra_gateway"}
}
```

不要把 `/usr/bin/python3` 当作项目 MCP 默认解释器。`start_mcp.sh` 会加载 `.env`
并使用 `.venv/bin/python`。验证时执行 JSON-RPC `initialize` 和 `tools/list`；
只有 initialize 响应不代表工具已加载。修改后完全退出并重启 Claude Code。

Claude 上行回复由 `transcript_watcher.py` 读取会话 JSONL 后推送飞书卡片；这条
链路只属于 Claude，不是 Antigravity RPA 的依赖。

## 6. Antigravity RPA

Antigravity 使用普通官方应用并由用户完成 Google 登录。Chrome for Testing 不属于
核心依赖。

项目依赖安装后，固定使用并授权：

```bash
PY_APP="$HOME/Applications/Astra Python 3.11.app"
PY_BIN="$PY_APP/Contents/MacOS/Python"
PYTHONPATH="$ROOT/.venv/lib/python3.11/site-packages:$ROOT" "$PY_BIN" - <<'PY'
from ApplicationServices import AXIsProcessTrusted
from src.processors.antigravity.locator import find_ide_window, get_input_state
print("accessibility:", AXIsProcessTrusted())
print("window:", find_ide_window())
print("input:", get_input_state())
PY
```

系统设置 → 隐私与安全性 → 辅助功能中，必须添加并打开 `Astra Python 3.11`；
授权临时 symlink、另一个 Python、`osascript` 都不能替代实际 RPA 解释器。

Antigravity RPA 会在 Accessibility 树中找到 `Message input`，粘贴后回读文本，
再执行 `Send message`。目标忙碌时保留 pending，不创建 `capture_task`，不无限
重试。当前数据库中的 Antigravity consumer 名称为 `antigravity`，bot 为 `ops`。

## 7. RPA 启停和单实例

长期运行建议用 LaunchAgent；临时调试才使用项目脚本。二者只能选一个：

```bash
# 脚本模式
./scripts/start_all.sh start
./scripts/start_all.sh start-ag
./scripts/start_all.sh status

# 或 LaunchAgent 模式：按本机已安装的 plist bootstrap/kickstart
launchctl print gui/$(id -u)/com.astra.gateway.claude-rpa
launchctl print gui/$(id -u)/com.astra.gateway.antigravity-rpa
```

检查同一 RPA 只有一个 worker：

```bash
ps -axo pid,command | grep -E '[Pp]ython.*-m (claude_code|antigravity)'
```

发现多个进程时先停掉旧 worker、清理 PID/锁文件，再恢复服务。不要在旧进程仍在
运行时反复执行启动命令。

## 8. 验收

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health
gh auth status
git branch --show-current
```

然后分别验证：

1. Claude Code 重启后出现 `mcp__astra-gateway__*` 工具；
2. 飞书下行消息只进入一个 Claude RPA；
3. Claude 回复逐条收到飞书卡片；
4. 飞书下行消息真实进入 Antigravity 输入框并发送；
5. 没有重复 RPA、无限终端或无人消费的 capture task；
6. 最后执行 `shasum -a 256 -c "$BK/MANIFEST.sha256"`。

问题根因和迁移中的真实验证记录见备份包 `MIGRATION_POSTMORTEM_20260823.md`。
