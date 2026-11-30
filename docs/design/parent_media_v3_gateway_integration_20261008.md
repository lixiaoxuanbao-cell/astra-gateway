# parent-media @3 网关协同对接说明

本文档记录 `astra_gateway` 对齐最新版 SmartBaby / AIService `smartbaby.parent-media@3` 的整改实现、接口契约与本地回归证据。

## 契约真源

- AIService 异步适配器契约：[AIService docs/parent-media-async-adapter-contract.md](https://github.com/<your-org>/AIService/blob/788f1cbfbb10ad5a096be98f711023641b49f51a/docs/parent-media-async-adapter-contract.md)
- SmartBaby / AIService 网关协同交接文档：[AIService docs/parent-media-gateway-handoff.md](https://github.com/<your-org>/AIService/blob/788f1cbfbb10ad5a096be98f711023641b49f51a/docs/parent-media-gateway-handoff.md)
- 迁移与部署说明：[AIService docs/smartbaby-parent-media-harness.md](https://github.com/<your-org>/AIService/blob/788f1cbfbb10ad5a096be98f711023641b49f51a/docs/smartbaby-parent-media-harness.md)

## 代码版本与基线

- AIService: 分支 `codex/parent-media-v3-coordination-20261008` (SHA `788f1cbfbb10ad5a096be98f711023641b49f51a`)
- SmartBaby: 分支 `codex/parent-media-v3-coordination-20261008` (SHA `1aaa8910e11484edf8a4bd9a051f56f5d149f868`)
- astra_gateway: 本任务开发分支 `codex/parent-media-v3-gateway-20261008`，基于 `develop` (初始 commit `f3102b01d3fc07a2bff402cb85a9b186081a7af3`)

## 核心实现与架构整改

1. **严格 @3 协议与模型收口 (`src/services/parent_media_contracts.py`)**：
   - 锁定 `policyVersion: "smartbaby.parent-media@3"`；
   - 媒体输入 answer 锁定为 `{body, factBasis:{coreFacts, boundaries}}`，拒绝旧三段回答；
   - RenderPlan 包含 `title`, `learningGoal`, `visualStyle`, `characters`, `continuityNotes`, `coReading`；`continuityNotes` 及 `coReading` 字段 (`closing`, `prompt`, `adultGuidance`, `conditions`) 均为非空白 string；
   - storybook 绘本页 `{pageNumber, text, visualPrompt, characterIds}` 从 1 连续编号，拒绝页级 `section` 和 `curiosityPrompt`；
   - 所有契约模型采用 `ConfigDict(extra="forbid", strict=True)`，严禁宽松类型隐式转换。

2. **Python RFC 8785 (JCS) 序列化与逐字节对齐**：
   - 彻底修复 UTF-16 码元排序、ECMAScript 有限浮点数与负零序列化、大整数与安全整数处理、非法 Unicode（孤立代理项）及非有限数拒绝；
   - 与 TypeScript `canonicalTargetJson` / `targetSha256` 生成的测试向量完全一致；
   - 保留历史任务只读兼容校验（`legacy_digest_of` 与 `digest_matches`），不原地改写旧任务摘要。

3. **完整原始工单持久化与幂等判定 (`src/services/chat_bridge_service.py`)**：
   - 同步段将完整原始请求保存于 `request_payload["wire"]`，参与 `request_digest` 计算，绝不丢失 `revision`、原 `capability` 等元数据；
   - 同 key 同 payload 幂等返回原 `task_id`（即使任务已完成）；
   - 请求头 `X-Idempotency-Key` 与 body `idempotency_key` 严格核对，不一致报 422；
   - 更改 payload 中任何字段（如 target, revision, model, instructions, limits）均返回 409 Conflict。

4. **双通道接口与异步轮询**：
   - 四个非 render 阶段（`input_review`, `planning`, `plan_review`, `post_review`）走 `/sync` 或 `/api/v1/chat-bridge/sync`，携带 `X-Async: true` / `Prefer: respond-async`，body `async: true`，返回 202 `{task_id, status: "queued", poll_url}`；轮询走 `/api/v1/chat-bridge/tasks/{task_id}`；
   - render 阶段走独立 `/api/v1/parent-media/tasks`，严格拒绝 body 包含 `async` 字段，202 仅返回 `{task_id, status: "queued"}`；轮询走 `/api/v1/parent-media/tasks/{task_id}`；
   - 禁止媒体工单进入 `/v1/chat/completions`。

5. **504 恢复与严格回执绑定**：
   - 兼容同步等待超时返回 504 时携带一致的 `X-Task-ID`, `X-Poll-URL`, `Location`；后台任务继续排队执行，调用方观察原 task，不创建新执行；
   - 观察视图严格绑定 `task_id`, `stage`, `requestId`, `targetDigest`, `provenance` 和 `receipt`；
   - 未知成本不伪造零价 receipt（缺失或不匹配时视为 `RECEIPT_UNAVAILABLE` 并报告 `failed`）；
   - GET 纯只读且不计费，终态不可变。

## 本地回归验证

- 测试命令：
  ```bash
  .venv/bin/python -m pytest tests/test_chat_bridge.py tests/test_parent_media_service.py tests/test_media_worker.py tests/test_media_testline_sync_stub.py tests/test_parent_media_v3_conformance.py -q
  ```
- 结果：**215 passed, 2 warnings**（覆盖 RFC 向量、严格形状校验、202轮询、504恢复、并发防重、409冲突、终态不可变、principal 隔离等）。
- 5阶段端到端 Loopback 联调（使用真实网关 handler 与 worker SQL 守卫）：
  - 阶段 1 (input_review): 202 `task_id=pmt_104babf3765746cfba838b2ec3992372` -> pass
  - 阶段 2 (planning): 202 `task_id=pmt_01d982a8cbb74b27bbd9b8747eb07dea` -> plan validated
  - 阶段 3 (plan_review): 202 `task_id=pmt_e7632b69664c4ae9bb3ee3ccfb5929ea` -> pass
  - 阶段 4 (render): 202 `task_id=pmt_ba93a2a7cb9b4d539289b7b29c5041a8` -> 3 assets, bare result schema
  - 阶段 5 (post_review): 202 `task_id=pmt_c44512519fbc4640badc683272cac335` -> pass

## 非财务协议整改（对齐 AIService 37f9c97 费用清理）

在合并 AIService 媒体 @3 (`788f1cbf`) 与费用清理 (`37f9c97d`) 时，网关全面剥离财务字段，升级为非财务元数据契约：

1. **`RenderLimits` 彻底移除财务字段**：
   - 移除 `maxAmount` 和 `currency`，仅保留 `maxAssetBytes`, `maxTotalAssetBytes`, `maxTextLength`。
   - 配置 `extra='forbid'`，若上游请求携带 `maxAmount` 或 `currency` 立即报 422 校验失败。
2. **`PostReviewTarget.probeEvidence` 强类型定义**：
   - 对齐 AIService 数组规范，契约严格定义为 `List[ProbeEvidenceItem]`（包含 `slot`, `sha256` (`^sha256:[0-9a-f]{64}$`), `byteLength`, `width`, `height`, `codec`, `durationMs?`, `fps?`, `audioTracks?`）。
   - 拒绝旧版 `dict` 映射格式（报 422）。
3. **`ResponseMetadata` 替代财务 `receipt`**：
   - 成功与失败 envelope 均携带 `{model: str, responseId: str}`（`responseId` 符合 `^[A-Za-z0-9][A-Za-z0-9:._/-]{0,159}$` 且与请求 model 严格绑定）。
   - 数据库模型 `parent_media_tasks` 新增 `response_metadata (JSONB)` 字段与对应 Alembic 迁移，落盘稳定持久化，确保多次 GET 重放元数据一致。
   - `get_chat_task_view` 保留只读平滑兼容视图，常规 `/v1/chat/completions` token usage 保持不变。

## 生产部署协调事项

1. **运行准入控制**：
   - 当前网关准入仍严格限定为 `parent.storybook` 测试线（`synthetic_fixture` 及获准的 `gemini-image-test` / `gemini-image` 模型）；
   - 视频生成（`parent.video`）及付费生产 render 保持为 phase 2，不自动开放。
2. **数据库与在途任务**：
   - 部署前排空或对账旧 `@1` 在途任务；
   - 确保应用最新数据库迁移（`d8fc5da433a3_add_response_metadata_to_parent_media_`），不得重写存量任务历史记录。
3. **超时与配置发布**：
   - AIService 需显式配置覆盖完整五阶段总超时（默认 stage deadline 1800s，HTTP 请求单次 30s 封顶）；
   - 正式环境使用经核准的 HTTPS origin 与环境变量 Secret。


## 2026-10-14：@3 / @4 版本边界补充

[GW-SB-MEDIA4-20261014](../plans/GW-SB-MEDIA4-20261014.md) 在独立严格模型中新增 @4 自然答案与媒体 cue 协议。原 @3 新请求、历史读取、原 key 重放、摘要及终态行为保留，不迁移历史任务，不混合两代 scene 字段。HTTP render 仅增加以 policyVersion 判别的请求类型接线；既有 storybook-only、synthetic-only、模型白名单和视频 phase-2 guard 保持。

新增 tests/integration/test_parent_media_v4_http.py 的 Uvicorn loopback socket、唯一合成 PostgreSQL schema/consumer、冻结 AIService transport 与原 worker SQL 验收，与本文历史 TestClient 证据分开。测试输出由明确标记的本地确定性 responder 提供，图片为合成 PNG；这不证明 Gemini 已生成、真实内容质量、视频执行能力或生产就绪。实际命令、精确 SHA 和非作者审查结论以本任务固定反馈和任务会话为准。

AIService 同一冻结 SHA 的旧 async-adapter-contract 文案仍称独立 parent.answer 为三段式；本轮遵循 parent.answer output.schema.json、runtime 与 tests 的自然答案结构。该文案矛盾作为 AIService 后续文档修正事项，本轮不修改 AIService。
