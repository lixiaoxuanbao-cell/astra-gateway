---
title: 飞书多维表格 MCP 服务设计
source: docs/design/feishu_bitable_mcp_design_20260825.md
type: design
status: active
version: "1.2"
created: 2026-08-25
updated: 2026-08-25
owner: astra
project: astra_gateway
---

# 飞书多维表格 MCP 服务设计

> 状态：**已实施（2026-08-25）** — 单测 40/40 通过，回归 97/97 通过，
> MCP 进程冒烟：tools/list 37 个工具（含 17 个 bitable_*），dispatch 链路验证可达。
> 待办：真实飞书端集成冒烟（需开通 bitable:app 权限后进行）。

## 1. 需求

在 astra-gateway MCP 服务中新增飞书多维表格（Bitable）能力：

1. **表格增删改查**（多维表格内数据表）
2. **记录增删改查**（数据表内行记录）
3. **推送飞书**（表格/记录摘要卡片推送到指定会话）

## 2. 现状结论（代码勘察）

| 事实 | 依据 |
|------|------|
| 代码库无任何 bitable 相关代码 | 全库 grep `bitable/Bitable/多维` 零命中 |
| MCP 工具按 `{domain}_tools.py` 组织 | `src/mcp/tools/{consumer,message,bot}_tools.py` |
| 工具注册需改 `mcp_server.py`（名称集合 + JSON Schema + dispatch） | `mcp_server.py:109-124, 646-650` |
| 飞书 API 走 lark-oapi SDK，token 由 SDK 自动管理 | `token_manager.py:63-70` |
| 凭证解析已有成熟链路 bot_id → env_suffix → env var | `src/config/channel_config.py:151-219` |
| 已有可复用基础设施：@retry 重试、TokenBucket 限流（5 QPS） | `feishu/utils/{retry,rate_limiter}.py` |
| `feishu_doc_service.py`（未提交）是同类服务参考样板 | services 层组合 converter 能力 |
| 消息卡片推送已有完整能力 | `FeishuSender.send_card` / `message_api.py` |
| MCP 幂等机制现成（120s TTL，仅 publish_doc 使用） | `mcp_server.py:55-105` |

## 3. 方案设计

### 3.1 分层架构（严格遵循现有依赖规则）

```
MCP 工具层   src/mcp/tools/bitable_tools.py          # 认证 + 参数校验 + 组装返回
业务服务层   src/services/feishu_bitable_service.py   # 凭证解析 + API 组合 + 推送编排
渠道适配层   src/services/channels/feishu/bitable_api.py  # 纯飞书 Bitable REST 封装（lark-oapi）
```

### 3.2 新增文件

#### `src/services/channels/feishu/bitable_api.py`（~300 行）

纯传输层，对标 `message_api.py` 模式，方法与飞书开放平台 API 一一对应：

| 分类 | 方法 | 对应 API |
|------|------|---------|
| App | `create_app(name, folder_token)` | POST /bitable/v1/apps |
| App | `get_app(app_token)` | GET /bitable/v1/apps/{app_token} |
| 表 | `list_tables(app_token)` | GET .../tables |
| 表 | `create_table(app_token, name, fields)` | POST .../tables/batch_create |
| 表 | `update_table(app_token, table_id, name)` | PATCH .../tables/{table_id} |
| 表 | `delete_table(app_token, table_id)` | DELETE .../tables/{table_id} |
| 字段 | `list_fields(app_token, table_id)` | GET .../fields（记录写入前查字段名/类型） |
| 字段 | `create_field(app_token, table_id, field_name, type, property)` | POST .../fields |
| 字段 | `update_field(app_token, table_id, field_id, field_name, property)` | PUT .../fields/{field_id} |
| 字段 | `delete_field(app_token, table_id, field_id)` | DELETE .../fields/{field_id} |
| 记录 | `list_records(app_token, table_id, page)` | GET .../records |
| 记录 | `search_records(app_token, table_id, filter)` | POST .../records/search |
| 记录 | `create_record(app_token, table_id, fields)` | POST .../records |
| 记录 | `update_record(app_token, table_id, record_id, fields)` | PUT .../records/{record_id} |
| 记录 | `delete_record(app_token, table_id, record_id)` | DELETE .../records/{record_id} |
| 记录 | `batch_create_records(app_token, table_id, records)` | POST .../records/batch_create |

所有方法套 `@retry`（可重试码 40001/40011）+ `TokenBucket` 限流。

#### `src/services/feishu_bitable_service.py`（~250 行）

业务层，对标 `feishu_doc_service.py`：

- `__init__(bot_id="astra")`：`get_bot_credentials(bot_id)` 取凭证 → 构建 `TokenManager` → `FeishuBitableApi` + 消息推送 client
- 表格/记录方法：透传 + 统一异常包装（`FeishuBitableError`）
- **推送能力**：
  - `push_table_card(chat_id, app_token, table_id, title)` — 表格摘要卡片（表名 + 记录数 + 深链）
  - `push_record_card(chat_id, app_token, table_id, record_id, fields, title)` — 记录内容卡片（字段键值对 + 深链 `{app_token}?table={table_id}&record={record_id}`）

#### `src/mcp/tools/bitable_tools.py`（~400 行）

认证与 `bot_tools` 相同（`registry.authenticate_consumer(api_key, api_secret)`）。
返回统一 `{"success": True, "data": ...}` / `{"success": False, "error": ...}`。

工具清单（16 个）：

| 工具名 | 入参（关键） |
|--------|-------------|
| `bitable_create_app` | name, bot_id |
| `bitable_list_tables` | app_token, bot_id |
| `bitable_create_table` | app_token, name, fields, bot_id |
| `bitable_update_table` | app_token, table_id, name, bot_id |
| `bitable_delete_table` | app_token, table_id, bot_id |
| `bitable_list_fields` | app_token, table_id, bot_id |
| `bitable_create_field` | app_token, table_id, field_name, type, property, bot_id |
| `bitable_update_field` | app_token, table_id, field_id, field_name, property, bot_id |
| `bitable_delete_field` | app_token, table_id, field_id, bot_id |
| `bitable_list_records` | app_token, table_id, page_size, page_token, bot_id |
| `bitable_search_records` | app_token, table_id, filter, bot_id |
| `bitable_create_record` | app_token, table_id, fields, bot_id |
| `bitable_batch_create_records` | app_token, table_id, records, bot_id |
| `bitable_update_record` | app_token, table_id, record_id, fields, bot_id |
| `bitable_delete_record` | app_token, table_id, record_id, bot_id |
| `bitable_push_card` | app_token, table_id, chat_id, record_id?, title?, bot_id |

写操作（create/delete 类）接入现有 `MCPIdempotency` 幂等防重。

### 3.3 修改文件（仅 2 处）

| 文件 | 改动 |
|------|------|
| `src/mcp/tools/__init__.py` | 导出 bitable 工具 |
| `src/mcp/mcp_server.py` | 新增 `_BITABLE_TOOL_NAMES` + JSON Schema 定义 + dispatch 分支 |

### 3.4 环境与权限前置（需用户在飞书后台操作，代码之外）

1. 对应 bot 的飞书应用开通 **Bitable 权限**：`bitable:app`（读写）；只读场景 `bitable:app:readonly`
2. 目标多维表格需把该应用**添加为协作者**（应用自己创建的表格天然有权限）
3. 若要用 `bitable_create_app` 新建多维表格并放入指定目录：需云文档权限 + 可选环境变量 `FEISHU_BITABLE_FOLDER_TOKEN`（加到 `.env.example`）
4. 推送消息权限现有应用已具备，无需新增

## 4. 测试计划

| 层级 | 文件 | 内容 |
|------|------|------|
| unit | `tests/test_bitable_api.py` | mock lark client：参数组装/分页/错误码分类/重试触发 |
| unit | `tests/test_bitable_tools.py` | mock service：认证失败/正常路径/幂等去重 |
| integration（冒烟，需真实 app_token） | 手动 MCP CLI | 建表→插记录→查→改→删→推送卡片 全链路 |

覆盖率目标 ≥80%；集成冒烟以「飞书群里真实收到卡片 + 记录真实写入」为验证标准，不以"调用返回 success"为准。

## 5. 决策点（已确认 2026-08-25）

| # | 问题 | 结论 |
|---|------|------|
| 1 | 「表格」是否支持新建多维表格 App 本身？ | ✅ 支持（`bitable_create_app`） |
| 2 | 推送形式 | ✅ 卡片（含深链可点击跳转） |
| 3 | 操作哪个 bot 的飞书应用？ | ✅ 参数 `bot_id`，默认 `astra`。说明：不是权限限制，是选择用哪个飞书应用的身份调 API——每个 bot 对应一套独立飞书凭证（6 套），应用需是目标表格协作者 |
| 4 | 字段（field）CRUD | ✅ 完整纳入本期（list/create/update/delete_field） |
| 5 | MCP 认证 | ✅ 一套认证，沿用现有 consumer api_key/api_secret，无新增。飞书侧 scope/协作者属飞书应用配置，与 MCP 调用方认证无关 |

## 6. 影响面与回滚

- 纯增量功能：不改任何现有工具/服务行为，不改数据库 schema（MCPIdempotency 表复用）
- 回滚 = 还原 `mcp_server.py`/`tools/__init__.py` 两处注册 + 删 3 个新文件
