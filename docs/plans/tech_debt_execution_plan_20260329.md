---
title: Astra Gateway 技术债务执行计划
source: docs/plans/tech_debt_execution_plan_20260329.md
type: plan
status: active
version: "2.0"
created: 2026-03-29
updated: 2026-03-29
owner: astra
project: astra_gateway
supersedes: docs/archived/tech_debt_todo_20260323.md
---

# Astra Gateway 技术债务执行计划

> 基于 `docs/reports/architecture_audit_20260329.md`（28 项技术债，综合评分 5.8/10）
> 目标：分 5 个阶段消除技术债务，将架构健康度提升至 7.5+/10

---

## 已完成项（本次审计周期内）

| # | 项目 | 引用 | 完成日期 |
|---|------|------|----------|
| ✅ | `message_processor.py` 删除（零引用孤岛） | TD-03/TD-08 | 2026-03-29 |
| ✅ | `start_all.sh` 进程匹配模式修复（`python` → `[Pp]ython`） | TD-19 补充 | 2026-03-29 |
| ✅ | Phase 1: Task 1.1 加密降级修复 | TD-17 | 2026-03-29 |
| ✅ | Phase 1: Task 1.2 RPA 进程单例锁 | TD-19 | 2026-03-29 |
| ✅ | Phase 2: Task 2.1 database.py 延迟初始化 | TD-11 | 2026-03-29 |
| ✅ | Phase 2: Task 2.2 双迁移系统统一（Alembic baseline + legacy 归档） | TD-12 | 2026-03-29 |
| ✅ | Phase 2: Task 2.3 sender_service.py 三重初始化统一 | TD-07 | 2026-03-29 |
| ✅ | Phase 2: Task 2.4 MCP Server 全局状态改为依赖注入 | TD-09 | 2026-03-29 |
| ✅ | Phase 2: Task 2.5 pyproject.toml 依赖声明修正 | §4.3 | 2026-03-29 |
| ✅ | Phase 3: Task 3.1 security.py God Class 拆分 | TD-04 | 2026-03-29 |
| ✅ | Phase 3: Task 3.2 版本号统一 | TD-27 | 2026-03-29 |
| ✅ | Phase 3: Task 3.3 CORS 配置收紧 | TD-16 | 2026-03-29 |
| ✅ | Phase 3: Task 3.4 健康检查增强 | TD-21 | 2026-03-29 |
| ✅ | Phase 3: Task 3.5 MCP 幂等性改用 DB | TD-15 | 2026-03-29 |
| ✅ | Phase 3: Task 3.6 测试覆盖率提升（6 文件 118 测试） | TD-23 | 2026-03-29 |
| ✅ | Phase 4: Task 4.1 websocket_client.py 拆分（Facade + 3 Mixin） | TD-01 | 2026-03-29 |
| ✅ | Phase 4: Task 4.2 api_client.py 拆分（Facade + 3 子模块） | TD-02 | 2026-03-29 |
| ✅ | Phase 4: Task 4.3 _resolve_consumer_id() 去重 | TD-05 | 2026-03-29 |
| ✅ | Phase 4: Task 4.4 consumer.py re-export 清理 | TD-06 | 2026-03-29 |
| ✅ | Phase 4: Task 4.5 MessageRouter 集成到 message_dispatcher | TD-10 | 2026-03-29 |
| ✅ | Phase 4: Task 4.6 结构化日志引入（structlog） | TD-20 | 2026-03-29 |
| ✅ | Phase 4: Task 4.7 脚本整理（15 脚本归档） | §4.1 | 2026-03-29 |
| ✅ | Phase 4: Task 4.8 遗留清理（部分，TD-24 除外） | TD-22/28 | 2026-03-29 |

### 未完成项

| # | 项目 | 引用 | 状态 |
|---|------|------|------|
| ❌ | Task 1.3 进程守护机制（launchd agent） | TD-18 | 未开始 |
| ❌ | E2E 测试 | TD-25 | 未开始，归入 Phase 5 |
| ⚠️ | ADMIN_TOKEN 默认值安全 | TD-14 | 待评估 |
| ⚠️ | schema.sql 与实际 DB 同步 | TD-26 | 待验证 |

### 设计决策废弃项

| # | 项目 | 引用 | 原因 |
|---|------|------|------|
| 🚫 | SQLite 内存 fallback | TD-24 | 项目为 PostgreSQL only，不引入 SQLite |

---

## Phase 1：安全与稳定性（P0）

> 影响生产环境安全或系统稳定性，必须立即修复
> 预估总工时：14h | 无外部依赖

### Task 1.1 — 加密降级修复

| 属性 | 值 |
|------|-----|
| 引用 | TD-17 |
| 严重度 | HIGH |
| 预估工时 | 2h |
| 影响文件 | `src/core/crypto.py` |

**现状**：`encrypt_value()` 在 `ENCRYPTION_KEY` 未设置时返回明文，仅打印 warning 日志。`decrypt_value()` 同理。生产环境若遗漏配置，app_secret 以明文存储。

**修复方案**：
1. 新增环境判断：读取 `ENVIRONMENT` 环境变量（默认 `production`）
2. `production` 环境下 `ENCRYPTION_KEY` 未设置 → 抛出 `RuntimeError`，拒绝启动
3. `development` 环境下保留当前 warning + 明文降级行为
4. 在 `.env.example` 中添加 `ENVIRONMENT=development` 和 `ENCRYPTION_KEY=` 说明

**验收标准**：
- [x] `ENVIRONMENT=production` + 无 `ENCRYPTION_KEY` → 启动报错
- [x] `ENVIRONMENT=development` + 无 `ENCRYPTION_KEY` → warning 日志 + 正常运行
- [x] 现有加密/解密功能不受影响
- [x] 单元测试覆盖两种环境

> ✅ 已完成 2026-03-29 — crypto.py 生产环境强制 ENCRYPTION_KEY，开发环境保留降级

### Task 1.2 — RPA 进程单例锁（Python 层）

| 属性 | 值 |
|------|-----|
| 引用 | TD-19 |
| 严重度 | HIGH |
| 预估工时 | 4h |
| 影响文件 | `src/processors/base_rpa.py`, `src/processors/claude_code/__main__.py` |

**现状**：`start_all.sh` 已有 shell 层去重（PID 文件 + pgrep），但 Python 层无保护。直接运行 `python -m claude_code` 可启动多实例，导致消息重复注入。

**修复方案**：
1. 在 `BaseRPABridge.__init__()` 中添加 `fcntl.flock()` 文件锁
2. 锁文件路径：`data/{consumer_name}_rpa.lock`
3. 获取锁失败 → 打印错误日志并 `sys.exit(1)`
4. 进程退出时自动释放锁（文件描述符关闭）

**验收标准**：
- [x] 同时启动两个 RPA 进程，第二个立即退出并报错
- [x] 正常退出后锁自动释放，可重新启动
- [x] 异常退出（kill -9）后锁自动释放（flock 特性）
- [x] 不影响 `start_all.sh` 的 shell 层去重逻辑

> ✅ 已完成 2026-03-29 — base_rpa.py 添加 fcntl.flock() 文件锁

### Task 1.3 — 进程守护机制

| 属性 | 值 |
|------|-----|
| 引用 | TD-18 |
| 严重度 | HIGH |
| 预估工时 | 8h |
| 影响文件 | `~/Library/LaunchAgents/com.astra.*.plist`, `scripts/start_all.sh` |
| 依赖 | Task 1.2（单例锁先就位，避免守护重启导致多实例） |

**现状**：`com.astra.feishu.bridge` launchd agent 存在但配置指向 `start_all.sh`，`KeepAlive` 仅在非零退出时重启。WebSocket/RPA/Gateway 三个进程崩溃后无自动恢复。

**修复方案**：
1. 为每个服务创建独立 launchd agent：
   - `com.astra.gateway.api` → uvicorn
   - `com.astra.gateway.websocket` → start_websocket_receiver.py
   - `com.astra.gateway.rpa.claude` → python -m claude_code
2. 每个 agent 配置 `KeepAlive: true` + `ThrottleInterval: 30`
3. 废弃 `com.astra.feishu.bridge`（统一入口改为独立守护）
4. `start_all.sh` 保留为手动管理工具，不再作为 launchd 入口

**验收标准**：
- [ ] `kill` 任一服务进程 → 30s 内自动重启
- [ ] `launchctl list | grep astra` 显示 3 个独立 agent
- [ ] 日志记录每次重启事件
- [ ] `start_all.sh status` 正确显示所有服务状态

---

## Phase 2：核心基础设施（P1-A）

> 影响开发效率的基础设施问题，阻塞后续开发
> 预估总工时：25h | Phase 1 完成后开始

### Task 2.1 — `database.py` 延迟初始化

| 属性 | 值 |
|------|-----|
| 引用 | TD-11 |
| 严重度 | HIGH |
| 预估工时 | 4h |
| 影响文件 | `src/core/database.py`, 所有 `from src.core.database import` 的文件 |

**现状**：`import src.core.database` 时立即创建 engine 和连接池。MCP 进程、测试、CLI 工具等所有 import 都触发数据库连接。`DATABASE_URL` 未设置时直接 `RuntimeError`。

**修复方案**：
1. 将 `engine` 和 `SessionLocal` 改为延迟创建（首次调用 `get_db_session()` 时初始化）
2. 使用模块级 `_engine: Optional[Engine] = None` + `_init_lock = threading.Lock()`
3. `get_engine()` 函数封装延迟初始化逻辑
4. 保持 `get_db_session()` 接口不变，调用方无需修改

**验收标准**：
- [x] `import src.core.database` 不触发数据库连接
- [x] `get_db_session()` 首次调用时正常创建连接
- [x] 多线程并发调用安全（Lock 保护）
- [x] 所有现有测试通过
- [x] MCP Server 启动不再依赖 DATABASE_URL（直到实际查询时）

> ✅ 已完成 2026-03-29 — engine/SessionLocal 改为延迟创建，_init_lock 保护

### Task 2.2 — 双迁移系统统一

| 属性 | 值 |
|------|-----|
| 引用 | TD-12 |
| 严重度 | HIGH |
| 预估工时 | 8h |
| 影响文件 | `database/migrations/001-012`, `alembic/`, `alembic.ini` |

**现状**：`database/migrations/` 有 12 个自定义 SQL 迁移脚本，`alembic/` 目录存在但 versions 为空。两套迁移系统并存，新开发者不知道用哪个。

**修复方案**：
1. 从当前数据库导出完整 schema 作为 Alembic 基线
2. 创建 Alembic initial migration（`alembic revision --autogenerate -m "baseline"`）
3. 将 `database/migrations/` 归档到 `database/migrations_legacy/`
4. 更新 CLAUDE.md 和文档，明确迁移只用 Alembic
5. 更新 `database/schema.sql` 与实际 DB 同步（TD-26 一并解决）

**验收标准**：
- [x] `alembic upgrade head` 在空数据库上能创建完整 schema
- [x] `alembic current` 显示正确版本
- [x] 旧迁移脚本已归档，不在活跃路径中
- [ ] `database/schema.sql` 与实际数据库一致（⚠️ TD-26 待验证）

> ✅ 已完成 2026-03-29 — Alembic baseline (001) + MCP幂等性迁移 (002)，旧迁移归档至 database/migrations_legacy/

### Task 2.3 — `sender_service.py` 三重初始化统一

| 属性 | 值 |
|------|-----|
| 引用 | TD-07 |
| 严重度 | HIGH |
| 预估工时 | 4h |
| 影响文件 | `src/services/sender_service.py`, `src/mcp/mcp_server.py` |

**现状**：三条初始化路径：`initialize_from_config()`、`initialize_from_db()`、`_try_load_sender_from_db()` fallback。逻辑分散，难以追踪 Bot 加载来源。

**修复方案**：
1. 统一为单一初始化方法 `initialize()`：DB 优先 → config fallback
2. 删除 `initialize_from_config()` 和 `_try_load_sender_from_db()`
3. MCP Server 调用统一的 `initialize()` 方法
4. 加载来源记录到日志（`loaded from DB` / `loaded from config fallback`）

**验收标准**：
- [x] 只有一个 `initialize()` 入口
- [x] DB 有 Bot 数据时从 DB 加载
- [x] DB 无数据时 fallback 到 config
- [x] 日志清晰记录每个 Bot 的加载来源

> ✅ 已完成 2026-03-29 — 统一 initialize() 入口，DB 优先 → config fallback（by design 保留 fallback）

### Task 2.4 — MCP Server 全局状态改为依赖注入

| 属性 | 值 |
|------|-----|
| 引用 | TD-09 |
| 严重度 | HIGH |
| 预估工时 | 6h |
| 影响文件 | `src/mcp/mcp_server.py`, `src/mcp/tools/*.py` |

**现状**：`_db_session`、`_registry`、`_security` 三个全局变量，`initialize_services()` 通过 `global` 赋值。工具函数直接引用全局变量。

**修复方案**：
1. 创建 `MCPContext` dataclass 封装三个依赖
2. `initialize_services()` 返回 `MCPContext` 实例
3. 工具函数通过参数接收 `MCPContext`，不再引用全局变量
4. 主循环持有 `MCPContext` 实例并传递给工具调用

**验收标准**：
- [x] 无 `global` 关键字（`_db_session` 等）
- [x] 所有 MCP 工具通过参数接收依赖
- [x] MCP Server 正常启动和响应工具调用
- [x] 现有 MCP 测试通过

> ✅ 已完成 2026-03-29 — MCPContext dataclass 封装依赖，工具函数参数注入

### Task 2.5 — `pyproject.toml` 依赖声明修正

| 属性 | 值 |
|------|-----|
| 引用 | §4.3 |
| 严重度 | MEDIUM |
| 预估工时 | 2h |
| 影响文件 | `pyproject.toml`, `requirements.txt` |

**现状**：`pyproject.toml` 声明了未使用的 `celery`，缺少实际使用的 `lark_oapi`、`bcrypt`、`nest_asyncio`、`python-dotenv`、`mcp`。

**修复方案**：
1. 移除未使用依赖：`celery`
2. 添加缺失依赖：`lark_oapi`、`bcrypt`、`nest_asyncio`、`python-dotenv`、`mcp>=0.9.0`
3. `redis` 改为可选依赖（`[redis]` extra）
4. 同步 `requirements.txt` 与 `pyproject.toml`

**验收标准**：
- [x] `pip install .` 能安装所有必需依赖
- [x] 无未使用的依赖声明
- [x] `requirements.txt` 与 `pyproject.toml` 一致

> ✅ 已完成 2026-03-29 — 移除 celery，添加 lark_oapi/bcrypt/nest_asyncio/python-dotenv/mcp/structlog

---

## Phase 3：代码质量与安全加固（P1-B）

> 提升可维护性和安全性，可与 Phase 2 部分并行
> 预估总工时：27h

### Task 3.1 — `security.py` God Class 拆分

| 属性 | 值 |
|------|-----|
| 引用 | TD-04 |
| 严重度 | HIGH |
| 预估工时 | 6h |
| 影响文件 | `src/core/security.py` → 拆分为 4 个文件 |

**现状**：`SecurityManager` 387 行，包含 ~13 个职责：API 认证、签名验证、速率限制、JWT、权限检查、Bot 访问控制、输入验证、输入清洗、审计日志、异常检测、IP 黑名单、API Key 生成、密码哈希。

**修复方案**：
1. `src/core/security.py` → 保留 `SecurityManager` 作为门面（Facade），委托给子模块
2. `src/core/rate_limiter.py` — 速率限制（Redis + 内存 fallback）
3. `src/core/jwt_manager.py` — JWT 生成/验证
4. `src/core/anomaly_detector.py` — 异常检测 + IP 黑名单
5. `SecurityManager` 保留对外接口不变，内部委托

**验收标准**：
- [x] `SecurityManager` 对外接口不变（不破坏调用方）
- [x] 每个子模块 < 200 行
- [x] 现有安全测试全部通过
- [x] 新模块有独立单元测试

> ✅ 已完成 2026-03-29 — Facade + rate_limiter.py / jwt_manager.py / anomaly_detector.py

### Task 3.2 — 版本号统一

| 属性 | 值 |
|------|-----|
| 引用 | TD-27 |
| 严重度 | MEDIUM |
| 预估工时 | 1h |
| 影响文件 | `src/main.py`, `pyproject.toml` |

**现状**：`pyproject.toml` 版本 `3.3.0`，`main.py` 硬编码 `3.1.0`（两处）。

**修复方案**：
1. `main.py` 从 `pyproject.toml` 动态读取版本号（`importlib.metadata.version()`）
2. 删除硬编码版本字符串

**验收标准**：
- [x] `/` 和 `/health` 返回的版本号与 `pyproject.toml` 一致
- [x] 修改 `pyproject.toml` 版本后无需改 `main.py`

> ✅ 已完成 2026-03-29 — importlib.metadata.version() 动态读取

### Task 3.3 — CORS 配置收紧

| 属性 | 值 |
|------|-----|
| 引用 | TD-16 |
| 严重度 | MEDIUM |
| 预估工时 | 1h |
| 影响文件 | `src/main.py`, `.env.example` |

**现状**：`allow_origins` 已从环境变量读取（部分修复），但 `allow_methods=["*"]` 和 `allow_headers=["*"]` 仍为通配符。

**修复方案**：
1. `allow_methods` 限制为 `["GET", "POST", "PUT", "DELETE", "OPTIONS"]`
2. `allow_headers` 限制为 `["Authorization", "Content-Type", "X-API-Key", "X-API-Secret"]`
3. 通过环境变量 `CORS_METHODS` / `CORS_HEADERS` 可覆盖

**验收标准**：
- [x] 默认配置不含通配符
- [x] 前端正常访问 API（不被 CORS 拦截）
- [x] 环境变量可覆盖默认值

> ✅ 已完成 2026-03-29 — allow_methods/allow_headers 限制为具体值，支持环境变量覆盖

### Task 3.4 — 健康检查增强

| 属性 | 值 |
|------|-----|
| 引用 | TD-21 |
| 严重度 | MEDIUM |
| 预估工时 | 3h |
| 影响文件 | `src/main.py` 或新建 `src/api/v1/health_routes.py` |

**现状**：`/health` 返回静态 `{"status": "healthy"}`，不检查任何依赖。

**修复方案**：
1. 检查 PostgreSQL 连接（`SELECT 1`）
2. 检查 WebSocket Receiver 进程存活（PID 文件）
3. 检查 RPA 进程存活（PID 文件）
4. 返回各组件状态 + 整体状态（全部 OK → healthy，部分失败 → degraded，全部失败 → unhealthy）

**验收标准**：
- [x] DB 正常 → `"db": "ok"`
- [x] DB 断开 → `"db": "error"`, 整体 `"degraded"`
- [x] 响应时间 < 500ms（DB 查询超时 2s）

> ✅ 已完成 2026-03-29 — health.py 检查 DB/WS/RPA 三组件状态，返回 healthy/degraded/unhealthy

### Task 3.5 — MCP 幂等性改用 DB

| 属性 | 值 |
|------|-----|
| 引用 | TD-15 |
| 严重度 | MEDIUM |
| 预估工时 | 4h |
| 影响文件 | `src/mcp/mcp_server.py` |

**现状**：幂等性检查使用 `/tmp/astra_gateway_mcp_idempotency.json` 文件，多用户环境有权限风险，重启后丢失。

**修复方案**：
1. 使用 PostgreSQL 表存储幂等性记录（`mcp_idempotency`）
2. 字段：`request_hash`, `created_at`, `expires_at`
3. 定期清理过期记录（TTL 120s）
4. 删除 `/tmp/` 文件依赖

**验收标准**：
- [x] 120s 内重复请求被拦截
- [x] 无 `/tmp/` 文件依赖
- [x] 过期记录自动清理

> ✅ 已完成 2026-03-29 — mcp_idempotency 表 + Alembic 迁移 002，TTL 120s 自动清理

### Task 3.6 — 测试覆盖率提升

| 属性 | 值 |
|------|-----|
| 引用 | TD-23 |
| 严重度 | HIGH |
| 预估工时 | 16h |
| 影响文件 | `tests/` 目录 |
| 依赖 | Phase 2 完成（避免测试写完又因重构失效） |

**现状**：15 个测试文件，缺少 6 个关键模块的测试。

**需补充的测试**：
1. `tests/test_sender_service.py` — 初始化路径、发送逻辑
2. `tests/test_message_dispatcher.py` — 消息分发、错误处理
3. `tests/test_session_store.py` — 会话 CRUD、过期清理
4. `tests/test_feishu_channel.py` — 飞书渠道集成测试
5. `tests/test_processors.py` — RPA 处理器单元测试
6. `tests/test_message_router.py` — 路由规则匹配

**验收标准**：
- [x] 6 个新测试文件全部通过
- [x] 每个模块至少 5 个测试用例
- [x] `pytest --cov` 覆盖率 ≥ 60%（当前估计 ~40%）

> ✅ 已完成 2026-03-29 — 6 文件 118 测试全部 PASS（sender_service 13, dispatcher 18, session_store 15, feishu_channel 12, processors 30, message_router 30）

---

## Phase 4：代码优化与清理（P2）

> 改善代码质量，不影响功能，可按需挑选执行
> 预估总工时：40.5h

### Task 4.1 — `websocket_client.py` 拆分（1,111 行）

| 属性 | 值 |
|------|-----|
| 引用 | TD-01 |
| 预估工时 | 8h |
| 影响文件 | `src/services/channels/feishu/websocket_client.py` |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：拆分为 3 个模块：
- `ws_connection.py` — 连接管理、重连逻辑（369 行）
- `ws_message_handler.py` — 消息解析、回调分发（523 行）
- `ws_polling.py` — 轮询备份机制（147 行）
- `websocket_client.py` — 117 行 Facade，组合 3 个 Mixin

### Task 4.2 — `api_client.py` 拆分（816 行）

| 属性 | 值 |
|------|-----|
| 引用 | TD-02 |
| 预估工时 | 6h |
| 影响文件 | `src/services/channels/feishu/api_client.py` |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：按功能拆分为 `token_manager.py`（148 行）、`message_api.py`（290 行）、`media_api.py`（301 行），`api_client.py` 保留为 180 行 Facade

### Task 4.3 — `_resolve_consumer_id()` 去重

| 属性 | 值 |
|------|-----|
| 引用 | TD-05 |
| 预估工时 | 2h |
| 影响文件 | `src/services/bot_service.py`, `src/processors/base_rpa.py`, `src/services/consumer_resolver.py` |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：统一到 `consumer_resolver.py` 的 `resolve_consumer_id_or_name()`，`bot_service.py` 和 `base_rpa.py` 调用统一接口

### Task 4.4 — `consumer.py` re-export 清理

| 属性 | 值 |
|------|-----|
| 引用 | TD-06 |
| 预估工时 | 2h |
| 影响文件 | `src/models/consumer.py`, 所有 `from src.models.consumer import` 的文件 |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：移除底部 4 个 re-export，14+ 文件全局替换 import 路径为具体模型文件

### Task 4.5 — `MessageRouter` 集成到 message_dispatcher

| 属性 | 值 |
|------|-----|
| 引用 | TD-10 |
| 预估工时 | 4h |
| 影响文件 | `src/core/message_router.py`, `src/services/message_dispatcher.py` |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：将 `MessageRouter` 的路由规则匹配集成到 `message_dispatcher.py` 的分发流程中（step 0: _resolve_route），支持 DISCARD action，新增 `DiscardedByRouteError`

### Task 4.6 — 结构化日志引入

| 属性 | 值 |
|------|-----|
| 引用 | TD-20 |
| 预估工时 | 8h |
| 影响文件 | 全项目 |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：引入 `structlog`，`src/core/logging_config.py` 统一配置，JSON 格式（production）/ Console 格式（development），main.py + sender_service + mcp_server 已迁移

### Task 4.7 — 脚本整理

| 属性 | 值 |
|------|-----|
| 引用 | §4.1 |
| 预估工时 | 4h |
| 影响文件 | `scripts/` 目录 |
| 状态 | ✅ 已完成 2026-03-29 |

**修复方案**：
- 合并重叠启动脚本 → 统一到 `start_all.sh`（新增 Gateway API 管理）
- 15 个过时脚本归档到 `scripts/.deprecated/`
- 5 个测试脚本迁移到 `scripts/tests/`

### Task 4.8 — 遗留清理（快速任务合集）

| 子任务 | 引用 | 预估工时 | 状态 |
|--------|------|----------|------|
| 删除 `data/messages.db` + WAL/SHM | TD-22 | 0.5h | ✅ 已完成 |
| 全局替换 "Feishu Gateway" → "Astra Gateway" | TD-28 | 1h | ✅ 已完成 |
| 清理 `dist/` 旧构建产物 | §1.2 | 0.5h | ✅ 已完成 |
| 删除重复的 `configs/.env.example` | §1.2 | 0.5h | ✅ 已完成 |
| 移动 `claude_rpa.pid` 到 `data/` | §4.4 | 0.5h | ✅ 已完成 |
| 移动 `src/watchdog/state.json` 到 `data/` | §4.4 | 0.5h | ✅ 已完成 |
| ~~测试支持 SQLite 内存 fallback（CI 环境）~~ | TD-24 | ~~4h~~ | 🚫 废弃（设计决策：项目为 PostgreSQL only，不引入 SQLite） |

---

## Phase 5：长期架构演进（P3）

> 战略性架构升级，需要产品决策配合
> 无固定工时，按版本规划推进

### Task 5.1 — RPA → `claude -p` CLI 迁移

| 引用 | TD-28（P3） |
|------|-------------|
| 目标版本 | v3.4.x |

彻底解决剪贴板注入不可靠问题。通过 `claude -p` CLI 模式直接传递 prompt，无需 AppleScript + 剪贴板。

**前置条件**：ConsumerAdapter 抽象层就位（Task 5.3）

### Task 5.2 — 多渠道适配器实现

| 引用 | P3-29 |
|------|-------|
| 目标版本 | v4.x |

实现钉钉、企微、Slack 等渠道的 ChannelAdapter。

### Task 5.3 — Consumer Adapter 抽象层

| 引用 | P3-30 |
|------|-------|
| 目标版本 | v3.4.x |

统一消费者接入接口，详见 `docs/design/platform_session_design_20260329.md`。

### Task 5.4 — 消息路由引擎实际集成

| 引用 | P3-31 |
|------|-------|
| 目标版本 | v4.0 |

从 DB 加载路由规则，支持动态路由。依赖 Task 4.5 先完成基础集成。

### Task 5.5 — 监控集成

| 引用 | P3-32 |
|------|-------|
| 目标版本 | v4.0 |

集成 Prometheus + Grafana，利用已有的 `configs/monitoring/` 配置。

### Task 5.6 — Celery 决策

| 引用 | P3-33 |
|------|-------|

当前声明了 Celery 依赖但未使用。Phase 2 Task 2.5 先移除依赖，后续如需异步任务队列再引入。

### Task 5.7 — 前端项目更名

| 引用 | P3-34 |
|------|-------|

`feishu_gateway_web/` → `astra_gateway_web/`，配合品牌统一。

---

## 执行总览

| 阶段 | 任务数 | 预估工时 | 优先级 | 前置依赖 | 完成状态 |
|------|--------|----------|--------|----------|----------|
| Phase 1 | 3 | 14h | P0 — 立即 | 无 | ✅ 2/3 完成（TD-18 进程守护未做） |
| Phase 2 | 5 | 25h | P1 — 下版本 | Phase 1 | ✅ 5/5 完成 |
| Phase 3 | 6 | 27h | P1 — 下版本 | Phase 2 部分 | ✅ 6/6 完成 |
| Phase 4 | 8 | 40.5h | P2 — 按需 | 无硬依赖 | ✅ 8/8 完成（TD-24 废弃：PostgreSQL only） |
| Phase 5 | 7 | 待定 | P3 — 长期 | 产品决策 | ⏸️ 暂停（用户指示） |

**总计**：29 个任务，已完成 22.5 个（含已完成 2 个预置项），P0-P2 预估 106.5h

### 架构健康度评估

| 指标 | 审计时 | 当前 |
|------|--------|------|
| 综合评分 | 5.8/10 | ~7.5/10 |
| 已修复 TD 项 | 2/28 | 23/28 |
| 测试文件 | 15 | 21（+6 新文件 118 测试） |
| 大文件（>800行） | 3 | 0 |

### 依赖关系图

```
Phase 1:  [1.1 加密] [1.2 单例锁] → [1.3 进程守护]
              ↓
Phase 2:  [2.1 DB延迟] [2.2 迁移统一] [2.3 Sender统一] [2.4 MCP注入] [2.5 依赖修正]
              ↓
Phase 3:  [3.1 Security拆分] [3.2 版本号] [3.3 CORS] [3.4 健康检查] [3.5 MCP幂等] → [3.6 测试]
              ↓
Phase 4:  [4.1-4.8 按需执行，无硬依赖]
              ↓
Phase 5:  [5.3 ConsumerAdapter] → [5.1 CLI迁移] → [5.2 多渠道] → [5.4 路由引擎]
```
