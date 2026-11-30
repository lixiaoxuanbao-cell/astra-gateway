---
title: Astra 整体部署指南（gateway 代码 + Claude agent 侧）
source: docs/ops/agent_deployment_guide.md
type: ops
status: active
version: "1.0"
created: 2026-08-25
updated: 2026-08-25
owner: astra
project: astra_gateway
---

# Astra 整体部署指南

## 要解决的问题

回复推送（Claude→飞书）依赖三件 **agent 侧资产**，历史上活在 `~/.claude/` 里
不进 git——换机部署后 gateway 起来了，Claude 却不能给飞书发消息。
本指南将 agent 侧资产收编进仓库 `agent/`，凭证按实例引导，实现整体部署。

## 资产与凭证总览

| 资产 | 位置 | 进 git |
|------|------|--------|
| MCP 注册 | 项目 `.mcp.json`（`${HOME}` 展开，指向 start_mcp.sh） | ✅ |
| MCP 启动脚本 | `scripts/mcp/start_mcp.sh`（相对推导 + source `.env`） | ✅ |
| watcher + 拉起 hook | `agent/hooks/`（安装到 `~/.claude/hooks/`） | ✅ |
| hooks 注册片段 | `agent/settings_hooks.json`（install 合并进 settings.json） | ✅ |
| **gateway 凭证** | `.env`（DB/飞书 app/ADMIN_TOKEN/ENCRYPTION_KEY） | ❌ 不进 |
| **agent 凭证** | `~/.astra/agent.env`（600，bootstrap 生成/迁移） | ❌ 不进 |

**原则**：装文件不需要凭证（install.sh），领凭证需要运维授权（bootstrap.sh，
ADMIN_TOKEN）；凭证按实例生成，不提取、不迁移、不共享，git 与注册处零凭证。

## 新机首次部署

```bash
# 1. 代码 + 配置
git clone <repo> && cd astra_gateway
cp .env.example .env && vi .env        # DB 密码/飞书 APP 凭证/ADMIN_TOKEN/ENCRYPTION_KEY

# 2. 基础设施 + 服务
docker compose up -d postgres redis
docker compose build gateway_api websocket_receiver && docker compose up -d
.venv/bin/python -m alembic upgrade head 2>/dev/null || alembic upgrade head
scripts/start_all.sh start && scripts/start_all.sh status

# 3. agent 侧
agent/bootstrap.sh                     # ADMIN_TOKEN 授权注册 consumer → ~/.astra/agent.env
agent/install.sh                       # hooks + settings 注册 + 清理全局 MCP 注册

# 4. 新实例 bot 归属绑定（权限模型为 Bot.owner_consumer_id 制）
#    将部署所用 bot 指向 bootstrap 创建的 consumer（consumer_name 见注册输出）：
docker exec astra_gateway_db psql -U gateway_user -d astra_gateway -c \
  "UPDATE bots SET owner_consumer_id=(SELECT consumer_id FROM consumers WHERE name='<consumer_name>' AND status='active') WHERE bot_id='astra';"

# 5. 验证（全部通过才算完成）
scripts/mcp/smoke_mcp.sh               # ① MCP 握手（initialize + tools≥30）
# ② 端到端：飞书群发一条消息 → RPA 注入 → 回复卡片回群
# ③ watcher 活体：agent 会话产出回复 → 飞书卡片送达
```

## 第二台自有机器

api_secret 仅注册时返回一次（C03），无法再次读取，两条正路：

1. **复制**：`scp` 首机的 `~/.astra/agent.env` 到新机（600）——两机共用一对
   consumer 凭证，适合个人多机；
2. **轮换**：`POST /api/v1/consumers/rotate-keys`（Bearer ADMIN_TOKEN 鉴权）——
   生成新凭证并作废旧凭证，适合单机更换/疑似泄漏。

切勿把 `agent.env` 或 `.env` 提交进 git 或塞进 `~/.claude.json`。

## 给他人部署（独立实例）

对方 clone 仓库后跑的是**自己的 gateway 实例**：自己的 `.env`、自己的 DB、
自己的 consumer（bootstrap 在对方实例上注册）。你的凭证永不出你的机器。
若只是**代管你的实例**：机器物理访问 = 全部凭证，代码层无法约束，流程上
部署完成后立即 rotate-keys。

## 已知限制与决策点（2026-08-25）

1. **权限模型为 Bot 归属制**（迁移 012 后）：`validate_consumer_access` 仅认
   `Bot.owner_consumer_id`，consumer 的 `permissions` 列不参与 send 判定。
   因此**多 consumer 共享同一 bot**（如多机各自独立凭证推同一群）当前不支持，
   多机场景需共用 owner 凭证或扩展为多对多授权（`consumer_bot_mappings` 为
   遗留表可复活）——属模型变更，待专项设计确认。
2. `~/.claude.json` 若被 Claude Code 运行时写回，全局 MCP 注册可能复活，
   重跑 `agent/install.sh` 即可再清理（幂等）。
3. `data/md_doc_map.json`（文档镜像映射）换机需随备份恢复，否则同一 md 会
   重复创建飞书文档。

## 相关文档

- `docs/design/feishu_doc_mirror_design_20260825.md`（watcher 文档同步链路）
- `docs/ops/factory_reset_recovery_guide.md`（整机恢复，含本指南的备份清单）
