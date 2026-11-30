# Claude Code Hooks（飞书双向通讯脚本）

> 从 `~/.claude/hooks/` 收纳入库的在用脚本。本机 `~/.claude/hooks/` 仍是运行时真身，此处为版本管理与换机恢复的权威副本（仓库版凭证走环境变量，不含明文密钥）。
> 换机恢复全流程见 `docs/ops/factory_reset_recovery_guide.md`。

## 脚本清单

| 脚本 | 挂载点 | 状态 | 作用 |
|------|--------|------|------|
| `transcript_watcher.py` | 由 start_watcher_hook.sh 拉起 | **在用（核心）** | tail 会话 JSONL（1s 轮询）→ 新 assistant 消息逐条推飞书卡片；dedup 在 `/tmp/tw_last_uuid_<hash>`，日志在 `/tmp/transcript_watcher_<hash>.log` |
| `start_watcher_hook.sh` | PostToolUse, matcher `*` | **在用** | 会话首次工具调用时自动拉起 watcher（pgrep 防重复） |
| `check_file_size.sh` | PreToolUse, matcher `Read` | **在用** | 大文件（>500 行）无 limit 读取时警告，保护上下文 |
| `status_display.sh` | PostToolUse, matcher `!Bash` | **在用** | 状态栏（依赖 `jq`） |
| `feishu_sync_assistant.sh` | Stop | 已停用 | 会话空闲时批量推送（被 watcher 取代；脚本首行 `exit 0` 硬停用） |
| `auto_feishu_sync_v4.sh` | PostToolUse, matcher `DISABLED` | 已停用 | Bash 输出关键字过滤推送（matcher 改回 `Bash` 可恢复） |

## 安装（新机器）

```bash
# 1. 复制到 ~/.claude/hooks/
mkdir -p ~/.claude/hooks
cp scripts/claude_hooks/* ~/.claude/hooks/
chmod +x ~/.claude/hooks/*.sh ~/.claude/hooks/*.py

# 2. 配置凭证（环境变量，勿写进脚本）
#    在 ~/.claude/settings.json 的 "env" 块加入：
#    "ASTRA_API_KEY":    "<consumer api_key>",
#    "ASTRA_API_SECRET": "<consumer api_secret>",
#    "ASTRA_GATEWAY_URL": "http://localhost:8000/api/v1/messages/send"   # 可省，默认此值
```

`settings.json` hooks 注册模板（与当前在用配置一致）：

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Read", "hooks": [{ "type": "command", "command": "~/.claude/hooks/check_file_size.sh" }] }
    ],
    "Stop": [
      { "matcher": "DISABLED", "hooks": [{ "type": "command", "command": "~/.claude/hooks/feishu_sync_assistant.sh" }] }
    ],
    "PostToolUse": [
      { "matcher": "*", "hooks": [{ "type": "command", "command": "~/.claude/hooks/start_watcher_hook.sh" }] },
      { "matcher": "!Bash", "hooks": [{ "type": "command", "command": "~/.claude/hooks/status_display.sh" }] }
    ]
  }
}
```

## 工作原理

```
Claude Code 会话 JSONL（~/.claude/projects/**.jsonl）
    ↑ tail（1s 轮询，uuid|text_fp 双重 dedup）
transcript_watcher.py
    ↓ HTTP POST（卡片消息）
gateway /api/v1/messages/send → 飞书
```

- watcher 从 assistant 消息里的【消息路由上下文】块反查 bot_id/chat_id，实现按会话回路由
- 首次启动定位到最后一条消息，不会补推历史
- 推送失败即暂停循环等下次拉起重试（dedup 文件保证不重不漏）

## 排障

| 症状 | 查法 |
|------|------|
| 飞书收不到回复 | `tail /tmp/transcript_watcher_*.log`；确认 gateway 容器 Up 且能解密 bot secret（ENCRYPTION_KEY 链路） |
| watcher 没起来 | 会话里任意工具调用会触发 start_watcher_hook；手动：`nohup python3 ~/.claude/hooks/transcript_watcher.py <transcript路径> <session> &` |
| 重复推送 | 删对应 `/tmp/tw_last_uuid_*` 会触发重推，正常情况勿动；确认无多个 watcher 进程（`pgrep -f transcript_watcher`） |
| Stop hook 双推 | Stop 事件忽略 matcher，脚本内 `exit 0` 才是真停用，勿删首行 |

## 凭证获取

`ASTRA_API_KEY/SECRET` 为 gateway 中已注册 consumer 的凭证（本机为 `claude_*` 开头的 CLI consumer）。可在数据库 `consumers` 表或注册时的输出找到；恢复出厂场景已包含在备份包 `.env` / DB dump 中。
