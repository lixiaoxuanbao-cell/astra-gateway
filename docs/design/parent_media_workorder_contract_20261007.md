---
title: 测试渲染管线 v4 · 媒体工单契约与接入说明
source: docs/design/parent_media_workorder_contract_20261007.md
type: design
status: active
version: "1.1"
created: 2026-10-07
updated: 2026-10-07
owner: astra
project: astra_gateway
---

# 测试渲染管线 v4：媒体工单契约与接入说明

> 上游契约真源：AIService 仓库 `docs/parent-media-async-adapter-contract.md`（2026-10-07 冻结）
> 本文是 gateway 侧的实现交付：Agent（Antigravity daemon）怎么接单回写、AIService 怎么配路由。

## 1. 链路总览

```
smartbaby（零改动）
   ↕ 自家方言
AIService render 阶段（异步任务制，Codex 已交付，commit 2325660）
   ↕ POST /api/v1/parent-media/tasks（Bearer 部署密钥）
gateway 适配器（本仓库，本次交付）
   ├─ 原子入表 parent_media_tasks（幂等键绑定）
   └─ 同事务写工单票 → received_messages
        ↓ Agent daemon 取票（bot_id=ops, status=pending）
Gemini 渲染 → 直接回写 parent_media_tasks
   ← AIService 轮询 GET /api/v1/parent-media/tasks/{task_id}
```

- 测试期成本回执 receipt 恒为 `amount: "0"`；上生产 = 同一插槽换火山翻译 adapter。
- 开关：`PARENT_MEDIA_ADAPTER_SECRET` 未配置 = 端点存在但一律 503，全链路关闭。

## 2. gateway 端点（契约 §2/§5 的实现）

| 端点 | 行为 |
|---|---|
| `POST /api/v1/parent-media/tasks` | 校验（未知字段/空 pages 或 scenes 422 / 摘要不符 400）→ 已有绑定重放或同 key 异 payload 409 → 新工单部署准入（不支持则 422）→ 原子绑定与投票 → 202 `{task_id, status:"queued"}` |
| `GET /api/v1/parent-media/tasks/{task_id}` | 纯观察，无副作用；未知 404；字段形状按状态精确输出 |

鉴权：`Authorization: Bearer $PARENT_MEDIA_ADAPTER_SECRET`（常数时间比较，env 无默认值）。

当前部署只接收 `parent.storybook` + `synthetic_fixture`，模型名允许
`gemini-image-test`（文档测试名）和 `gemini-image`（当前路由别名）。新工单使用
`parent.video`、`real` 或其他模型时返回清晰的 422，且不创建任务或工单票。
已有幂等绑定先按原契约处理：同 payload 重放仍返回原 task_id 与 202，同 key
异 payload 仍为 409，不因当前部署准入规则变化而改变历史任务的重放行为。

环境变量（`.env.example` 已有模板）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `PARENT_MEDIA_ADAPTER_SECRET` | 无（必填才启用） | 部署密钥，AIService 侧同值 |
| `PARENT_MEDIA_PRINCIPAL` | `aiservice` | 幂等命名空间主体 |
| `PARENT_MEDIA_TICKET_CONSUMER_ID` | `antigravity` | 工单票归属 consumer（须存在） |
| `PARENT_MEDIA_TICKET_BOT_ID` | `ops` | Agent daemon 监听的 bot 通道 |

## 3. Agent接单契约（Antigravity daemon 侧）

### 3.0 投递与收尾（gateway 侧自动，渲染方零负担）

工单票由 **antigravity daemon（第三代输入端）** 自动投递，渲染方不需要轮询数据库：

- 取票谓词：`(consumer_id = antigravity 系列 OR bot_id='ops') AND status='pending'`，不筛消息类型；
- 投递内容：`format_media_workorder()` 生成**行动简报 + 完整信封 JSON**（含 claim/succeed/fail 命令行），
  经 agentapi 注入 ops 会话，标题「媒体工单 (pmw_…)」；
- 票据在**送达时即置 `completed`**（daemon 行为），渲染方全程不碰 received_messages；
- 配套行为规则：`~/.gemini/GEMINI.md` §媒体工单处理流程。

### 3.1 认票

```sql
SELECT * FROM received_messages
WHERE bot_id = 'ops'
  AND message_type = 'media_workorder'
  AND sender_id = 'svc_media'
  AND status = 'pending';
```

票面 `content` 即工单信封（中性标识，不带渠道/意图语义）：

```json
{
  "biz": "media.workorder.v1",
  "ref": "pmt_xxxxxxxxxxxx",
  "work": "parent.storybook",
  "model": "gemini-image-test",
  "brief": "Render the approved plan faithfully.",
  "specs": {
    "input": { "questionCore": "...", "ageRange": {}, "answer": {}, "spec": {} },
    "plan": { "title": "...", "visualStyle": "...", "characters": [], "pages": [] },
    "limits": { "maxAmount": "0", "currency": "CNY", "maxAssetBytes": 1048576,
                "maxTotalAssetBytes": 8388608, "maxTextLength": 2000 },
    "meta": { "revision": 0, "policyVersion": "smartbaby.parent-media@1",
              "promptVersion": "default@1", "provenance": "synthetic_fixture" }
  }
}
```

渲染要素：`specs.plan.pages[i].visualPrompt` 为提示词，风格锚 `plan.visualStyle`，
角色参考 `plan.characters`；输出尺寸/MIME 由 `specs.input.spec` 决定（如
`{pageCount, width, height, mimeType}`），**不得自行改尺寸或换模型**。

### 3.2 认领与回写（parent_media_tasks）

> 本节状态机已由 CLI 实现：`agent/media_worker/media_cli.py`（store/assets 模块），
> 额外带两道守卫：仅 `synthetic_fixture` 测试线可回写 receipt（防误吃正式计费线路）、
> 资产校验（尺寸/MIME/页数/字节上限逐项核对，不合规拒绝回写）。

```sql
-- 认领（防双抢：仅 queued 可转 running）
UPDATE parent_media_tasks SET status='running', updated_at=now()
WHERE task_id = :ref AND status = 'queued';

-- 成功
UPDATE parent_media_tasks SET
  status='succeeded',
  result_payload = :result,      -- 形状见下
  receipt_payload = :receipt,    -- 形状见下
  terminal_at = now(), updated_at = now()
WHERE task_id = :ref AND status = 'running';

-- 失败
UPDATE parent_media_tasks SET
  status='failed',
  error_code = :code,            -- ^[A-Z][A-Z0-9_]{0,79}$，如 RENDER_FAILED
  error_message = :msg,          -- ≤2000 字符，无控制字符，不含凭证/内部细节
  receipt_payload = :receipt,    -- 可选；无法确认完整计费时省略，不得伪造 0
  terminal_at = now(), updated_at = now()
WHERE task_id = :ref AND status = 'running';

-- 收尾：票置 completed，防重复消费（daemon 送达时已自动完成，渲染方无需执行）
UPDATE received_messages SET status='completed' WHERE message_id = :ticket_message_id;
```

### 3.2.1 CLI 用法（Agent实际执行的命令）

```bash
PY=/path/to/astra-gateway/.venv/bin/python
CLI=/path/to/astra-gateway/agent/media_worker/media_cli.py

$PY $CLI show    --ref pmt_xxx                      # 查看状态
$PY $CLI claim   --ref pmt_xxx                      # 认领 + 输出完整工单
$PY $CLI succeed --ref pmt_xxx --assets-dir <目录>   # 校验 page_N 图片并回写
$PY $CLI fail    --ref pmt_xxx --code RENDER_FAILED --message "<简短原因>"
```

出图要求：提示词取 `specs.plan.pages[i].visualPrompt`，风格锚 `plan.visualStyle`；
文件命名 `page_1.png … page_N.png`；尺寸/MIME 与 `specs.input.spec` 完全一致。

`result_payload`（契约 §5，逐字段精确）：

```json
{
  "assets": [
    { "slot": "page:1", "mimeType": "image/png", "dataBase64": "..." },
    { "slot": "page:2", "mimeType": "image/png", "dataBase64": "..." }
  ],
  "captions": []
}
```

- 每页恰好一个 asset，`slot` 严格为 `page:1..N` 顺序；绘本 `captions` 恒 `[]`。
- `dataBase64`：标准 padded RFC4648，无空白、无 data: 前缀；解码后为**精确尺寸、
  完整可解码**的 PNG/JPEG；单资产 ≤ `limits.maxAssetBytes`，总量 ≤ `maxTotalAssetBytes`。

`receipt_payload`：

```json
{ "amount": "0", "currency": "CNY", "model": "gemini-image-test", "receiptId": "gemini:pmt_xxxx" }
```

- `currency` 与票面 `limits.currency` 一致；`model` 与票面 `model` 一致；
  `receiptId` 对同一任务永不变。

### 3.3 铁律

1. **终态不可变**：succeeded/failed 之后该行永不再 UPDATE（含 result/receipt/error）。
2. **同 ref 幂等**：重复看到同一 ref 的票不重渲染（claim 只对 queued 生效）。
3. **不越权**：只动自己信封里的 ref，不碰其他任务/票据。
4. GET 侧轮询由 AIService 负责；票据由 daemon 送达时收尾——Agent**不需要通知任何人、不需要 ack 票据**，写完表即完成。

## 4. AIService 接入（AISERVICE_PARENT_MEDIA_ROUTES_JSON）

路由注册表是 **JSON 数组**（≤40 条）。零成本测试线必须走 `synthetic_fixture`
形态（`provenance:'real'` 强制 https + 正额成本上限 + 已验证计费档案，见
`parent-media-config.ts` 的边界校验；fixture 允许回环 http + 零成本 + 禁入
production 环境）：

```json
[
  {
    "ref": "media.storybook.local.v1",
    "model": "gemini-image-test",
    "url": "http://127.0.0.1:8000/api/v1/parent-media",
    "secretEnv": "PARENT_MEDIA_ADAPTER_SECRET_GW",
    "secretVersion": "v1",
    "provenance": "synthetic_fixture",
    "environments": ["development"],
    "verificationRef": "media.storybook.local.v1/loopback-fixture",
    "currency": "CNY",
    "maxAmount": "0",
    "timeoutMs": 30000,
    "maxResponseBytes": 33554432
  }
]
```

说明：
- `url` 是**基址**，AIService 会自动拼 `/tasks` 与 `/tasks/{task_id}`（契约 §1）。
- `secretEnv` 指向 AIService 进程环境里的变量名，其值 = gateway 的
  `PARENT_MEDIA_ADAPTER_SECRET`。
- `environments` 必须包含 AIService 的运行环境标识且不可含 `production`。
- 上生产：同一注册表里换一条 `provenance:'real'` 的火山 adapter 路由即可，
  smartbaby/gateway/Agent契约零改动（这是 v4 的核心收益）。

## 5. 上线步骤（gateway 侧）

1. `.env` 配置 `PARENT_MEDIA_ADAPTER_SECRET`（与 AIService env 同值）。
2. 迁移已执行：`f7b4d92ac6e1`（parent_media_tasks 表已在库）。
3. 重建 app 镜像并重启（容器 src 打进镜像，不挂载）：
   `docker compose build app && docker compose up -d app`（或经 start_all.sh）。
4. 验证：`curl -s -o /dev/null -w '%{http_code}' -X POST
   http://127.0.0.1:8000/api/v1/parent-media/tasks -H "Authorization: Bearer <secret>"`
   → 期待 422（空 body 被契约校验拒绝，证明路由与鉴权活着）。

启动或重启后先用 `media_cli.py show --ref <task_id>` 查看遗留工单。长期停在
`queued` / `running` 的任务应由人工核对 daemon 投递、渲染进程及已有资产；
确认无法继续后，再通过 `media_cli.py fail --ref <task_id> --code RENDER_FAILED
--message "<简短原因>"` 按 CLI 状态守卫收尾。不要重置终态，也不要因超时自动
重新生成；需另一次渲染时应提交新的幂等键。

> 2026-10-07 已点火并完成全链路 E2E：HTTP 提交（202）→ daemon 投递变换（简报+信封）→
> media_cli claim/succeed → GET 观察到 succeeded（3 页资产解码为合法 PNG、receipt 精确形状），
> 试验数据已清理。测试 43/43 绿（service 23 + worker 20）。

## 6. 已知边界（如实记录）

- 视频能力 schema 已支持（parent.video），当前部署的新工单准入会以 422 拒绝；
  Agent侧产出合规 MP4（H264/yuv420p、烧录字幕、精确 fps/时长）需 ffmpeg 组装管道，**排二期**。
- 终态不可变目前由 service 层守卫 + 本契约第 3.3 节约束，未加 DB 触发器
  （AIService 侧有触发器先例，如需强约束可后续补迁移）。
- 终态留存：表内永久保留（契约要求 ≥7 天，当前策略超出而非不足）。
