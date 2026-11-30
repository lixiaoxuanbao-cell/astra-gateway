---
title: Astra Gateway 服务管理指南
source: docs/ops/service_management.md
type: ops
status: active
version: "1.1"
created: 2026-03-26
updated: 2026-03-28
owner: astra
project: astra_gateway
---

# Astra Gateway 服务管理指南

## 服务清单

| 服务 | 说明 | 必需 |
|------|------|------|
| WebSocket | 接收飞书消息，写入数据库 | 是 |
| Claude Code RPA | 从数据库拉取消息，注入到 Claude Code 终端 | 是 |
| Antigravity RPA | 从数据库拉取消息，注入到 Antigravity IDE | 可选 |

## 管理工具

统一管理脚本：`scripts/start_all.sh`

```bash
cd /path/to/astra-gateway

# 启动所有服务（WebSocket + Claude RPA）
./scripts/start_all.sh start

# 停止所有服务
./scripts/start_all.sh stop

# 重启所有服务
./scripts/start_all.sh restart

# 查看服务状态
./scripts/start_all.sh status

# 强制清理所有残留进程（解决多实例问题）
./scripts/start_all.sh kill-all

# 查看日志
./scripts/start_all.sh logs          # 所有服务
./scripts/start_all.sh logs ws       # WebSocket
./scripts/start_all.sh logs claude   # Claude RPA
./scripts/start_all.sh logs ag       # Antigravity RPA

# 额外启动 Antigravity RPA
./scripts/start_all.sh start-ag
```

## 启动流程

### 标准启动

```bash
cd /path/to/astra-gateway
./scripts/start_all.sh start
```

脚本会自动：
1. 加载 `.env` 环境变量
2. 检查是否有残留进程（防止多实例）
3. 依次启动 WebSocket → Claude RPA
4. 验证每个服务启动成功
5. 显示服务状态面板

### 重启（代码更新后）

```bash
./scripts/start_all.sh restart
```

等价于 `stop` + 2秒等待 + `start`。

### 紧急清理

当出现多实例、进程残留等异常时：

```bash
./scripts/start_all.sh kill-all
./scripts/start_all.sh start
```

`kill-all` 会：
- 通过 PID 文件停止已知进程
- 通过进程特征扫描并清理残留进程
- 清理所有 PID 文件

## 日志文件

| 服务 | 日志路径 |
|------|----------|
| WebSocket | `logs/websocket.log` |
| Claude RPA | `logs/claude_rpa.log` |
| Antigravity RPA | `logs/antigravity_ide_rpa.log` |

## 常见问题排障

### 问题 1：消息重复注入

**现象**：同一条飞书消息被注入到终端两次

**原因**：存在多个 RPA 进程同时运行，各自拉取并注入同一条消息

**排查**：
```bash
# 检查 RPA 进程数量
ps aux | grep "python.*-m claude_code" | grep -v grep | wc -l
# 应该只有 1 个
```

**解决**：
```bash
./scripts/start_all.sh kill-all
./scripts/start_all.sh start
```

**预防**：始终使用 `start_all.sh` 管理服务，不要手动 `nohup` 启动

---

### 问题 2：WebSocket 启动失败 - 环境变量缺失

**现象**：`RuntimeError: DATABASE_URL environment variable is required`

**原因**：`.env` 文件不存在或未正确加载

**解决**：
```bash
# 确认 .env 存在
ls -la .env

# 确认关键变量
grep DATABASE_URL .env
grep ENCRYPTION_KEY .env
```

---

### 问题 3：session_id 为空

**现象**：RPA 日志中 `session_id:` 为空

**原因**：WebSocket 进程使用了旧代码，GatewaySession 创建失败

**排查**：
```bash
# 检查 WebSocket 日志中的错误
grep ERROR logs/websocket.log | tail -10
```

**解决**：重启 WebSocket 服务
```bash
./scripts/start_all.sh restart
```

---

### 问题 4：RPA 无法拉取消息

**现象**：RPA 日志显示 `WARNING: 无可用 bot_id，跳过消息拉取`

**原因**：`bot_service.py` 查询 Bot 表失败，或 Bot.owner_consumer_id 未配置

**排查**：
```bash
# 检查 Bot 配置
psql -h localhost -U postgres -d astra_gateway \
  -c "SELECT bot_id, owner_consumer_id, direction, status FROM bots;"
```

**解决**：确保目标 Bot 的 `owner_consumer_id` 已设置且 `status='active'`

---

### 问题 5：WebSocket 连接断开 / 进程死亡

**现象**：飞书消息不再被接收

**快速诊断**：
```bash
# 使用 ws_doctor 一键诊断
./scripts/ws_doctor.sh diagnose
```

**手动排查步骤**：
```bash
# 1. 检查进程是否存活
ps aux | grep start_websocket_receiver | grep -v grep

# 2. 检查 PID 文件
cat websocket_receiver.pid 2>/dev/null && echo "PID file exists" || echo "No PID file"

# 3. 检查网络连通性
curl -s --connect-timeout 5 https://open.feishu.cn/open-apis/ -o /dev/null -w "%{http_code}"

# 4. 检查最近日志错误
tail -50 logs/websocket.log | grep -E "ERROR|WARN"

# 5. 检查最后收到消息的时间
grep "收到消息" logs/websocket.log | tail -1
```

**常见根因**：
1. **网络波动** — DNS/SSL 错误导致连接断开，日志中出现 `nodename nor servname` 或 `SSLEOFError`
2. **进程意外退出** — 所有线程为 daemon=True，主线程异常退出后全部被杀
3. **无进程守护** — 没有 PM2/launchd 自动重启机制

**解决**：
```bash
# 方法 1：使用 ws_doctor 诊断+重启
./scripts/ws_doctor.sh restart

# 方法 2：手动重启
./scripts/start_all.sh restart
```

**预防**：配置 launchd 进程守护（参见下方"进程守护配置"章节）

---

### 问题 6：数据库连接失败

**现象**：`current transaction is aborted` 或连接超时

**排查**：
```bash
# 检查 PostgreSQL 是否运行
pg_isready -h localhost -p 5432

# 检查连接数
psql -h localhost -U postgres -c "SELECT count(*) FROM pg_stat_activity WHERE datname='astra_gateway';"
```

**解决**：重启所有服务（会重建连接池）
```bash
./scripts/start_all.sh restart
```

## 架构说明

```
飞书用户 → 飞书服务器
                ↓ WebSocket
        start_websocket_receiver.py
                ↓ 写入
        PostgreSQL (received_messages 表)
                ↓ 轮询
        Claude Code RPA (base_rpa.py)
                ↓ AppleScript 注入
        Claude Code 终端
                ↓ MCP 工具回复
        飞书用户
```

## 注意事项

1. **永远不要手动 nohup 启动服务** — 使用 `start_all.sh` 确保单实例
2. **代码修改后必须重启** — Python 不会热加载，旧进程使用旧代码
3. **kill-all 是安全的** — 只清理 Gateway 相关进程，不影响 PostgreSQL 和 Claude Code 本身
4. **Antigravity RPA 默认不启动** — 需要时用 `start-ag` 单独启动
5. **WebSocket 断连后优先用 ws_doctor.sh 诊断** — 先确认网络/进程状态再重启

## 诊断工具

### ws_doctor.sh — WebSocket 诊断修复工具

```bash
cd /path/to/astra-gateway

# 全面诊断（进程/网络/日志/数据库）
./scripts/ws_doctor.sh diagnose

# 诊断后自动重启
./scripts/ws_doctor.sh restart

# 实时查看 WebSocket 日志
./scripts/ws_doctor.sh tail
```

诊断覆盖项：
- 进程状态：PID 文件验证 + 实际进程检查 + 运行时间
- 网络连通性：DNS 解析 + HTTPS 连接 + WebSocket 端点可达性
- 日志分析：错误统计 + DNS/SSL 错误检测 + 最后收消息时间
- 数据库：PostgreSQL 状态 + pending 消息积压 + 活跃 Bot 数

## 故障时间线参考（2026-03-27 事件）

| 时间 | 事件 |
|------|------|
| 19:25 | 最后一条消息成功接收 |
| 19:32 | 网络波动开始，DNS 解析失败 |
| 19:32-08:54 | WebSocket 持续断连重连（数十次） |
| 08:54 | 日志停止更新，进程死亡 |
| 10:13 | 发现问题，手动诊断 |
| 10:15 | 手动重启恢复 |

**教训**：需要进程守护 + 健康检查告警，避免无人值守时长时间宕机。
