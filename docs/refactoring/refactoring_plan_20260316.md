---
title: Astra Gateway 重构执行方案 v1.0
source: docs/refactoring/refactoring_plan_20260316.md
type: design
status: active
version: "1.0"
created: 2026-03-16
updated: 2026-03-16
owner: astra
project: astra_gateway
supersedes: architecture_design_20260313.md
---

# Astra Gateway 重构执行方案 v1.0

**制定日期**: 2026-03-16
**基于**: 代码审查报告 v2.0 (code_review_20260315.md)
**约束**: C04（消费者注册接口无认证）本轮跳过
**原则**: 不修改代码，方案确认后再执行

---

## 目录

- [一、Phase 0: 安全修复方案（13 项）](#一phase-0-安全修复方案)
- [二、重复/冗余代码清理方案](#二重复冗余代码清理方案)
- [三、M14: consumer.py 模型拆分方案](#三m14-consumerpython-模型拆分方案)
- [四、新建文件与环境变量汇总](#四新建文件与环境变量汇总)

---

## 一、Phase 0: 安全修复方案

> 按严重程度排序：CRITICAL > HIGH。C04 本轮跳过。

---

### C01: 生产凭证硬编码

- **文件**: `src/mcp/client_cli.py:16-17`
- **当前代码**:
```python
API_KEY = "<REDACTED_API_KEY>"
API_SECRET = "<REDACTED_API_SECRET>"
```
- **问题**: API Key/Secret 明文硬编码，仓库可见即泄露
- **修复方案**:
  1. 改为 `os.environ["MCP_CLIENT_API_KEY"]`，无默认值
  2. `.env.example` 添加占位说明
  3. 数据库中轮换 `system_receiver` 的 api_key/api_secret

**影响文件**: `client_cli.py`, `.env.example`, 生产 `.env`, 数据库 consumers 表

---

### C02: Admin Token 硬编码（4 个文件）

- **文件**:
  - `src/api/v1/gateway.py:27` — 直接硬编码 `"admin-secret-token"`
  - `src/api/v1/bots.py:84` — `os.getenv("ADMIN_TOKEN", "admin-secret-token")`
  - `src/api/v1/chats.py:70` — 同上
  - `src/mcp/gateway_tools.py:378` — 将整文件删除

- **问题**: 弱默认令牌，3 个文件重复实现认证函数
- **修复方案**:
  1. **新建 `src/core/auth.py`** — 统一 admin token 校验
  2. 强制 `os.environ["ADMIN_TOKEN"]`，未设置则启动失败
  3. 使用 `hmac.compare_digest` 防时序攻击
  4. 三个路由文件改为 `from ...core.auth import verify_admin_token`

```python
# src/core/auth.py（新建）
_ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN")
if not _ADMIN_TOKEN:
    raise RuntimeError("ADMIN_TOKEN environment variable is required")

async def verify_admin_token(x_admin_token: str = Header(...)) -> bool:
    if not hmac.compare_digest(x_admin_token, _ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid admin token")
    return True
```

**影响文件**: 新建 `auth.py`, 修改 `gateway.py`/`bots.py`/`chats.py`, `.env.example`

---

### C03: API Secret 明文存储

- **文件**: `src/models/consumer.py:90-92`
- **当前代码**: `hmac.compare_digest(self.api_secret, api_secret)` — 明文比较
- **问题**: 数据库泄露则所有消费者凭证可用
- **修复方案**:
  1. 存储时使用 `bcrypt` 哈希
  2. 注册时仅返回一次明文
  3. 提供数据迁移脚本（现有明文→哈希）
  4. **注意**: `generate_signature()` 依赖明文 secret 做 HMAC，需评估是否有调用方，无则移除

**影响文件**: `consumer.py`, `registry.py`, `security.py`, 新建迁移脚本

---

### C05: JWT 密钥可猜测默认值

- **文件**: `src/core/security.py:32`
- **当前代码**: `os.environ.get("JWT_SECRET_KEY", "your-secret-key-change-in-production")`
- **修复方案**: 移除默认值，启动时校验长度 >= 32 字符，不达标则 `raise RuntimeError`

**影响文件**: `security.py`, `.env.example`

---

### C06: Watchdog 端点零认证

- **文件**: `src/api/v1/watchdog.py`（全部 4 个端点）, `src/mcp/mcp_server.py:296-303`
- **问题**: GET/POST/DELETE 全无认证，POST 可注入任务到 Claude Code 执行队列
- **修复方案**: 所有端点添加 `Depends(verify_admin_token)`，复用 C02 的统一认证模块

**影响文件**: `watchdog.py`, `mcp_server.py`, `auth.py`

---

### C07: Bot app_secret 明文存储

- **文件**: `src/api/v1/bots.py:141`
- **当前代码**: `app_secret_encrypted=bot_data.app_secret  # TODO: 加密存储`
- **问题**: 字段名叫 `encrypted` 但实际存明文
- **修复方案**:
  1. **新建 `src/core/crypto.py`** — Fernet 对称加密
  2. 入库前加密，使用时解密
  3. 加密密钥从 `ENCRYPTION_KEY` 环境变量读取

**影响文件**: 新建 `crypto.py`, `bots.py`, `bot.py`, `.env.example`

---

### C10: API Key 明文泄露到通知

- **文件**: `src/core/registry.py:407`
- **当前代码**: 通知内容含 `API Key: {consumer.api_key}`
- **修复方案**:
  1. **新建 `src/core/masking.py`** — 通用脱敏工具
  2. API Key 只显示前缀 + 末尾 4 位：`fg_****D1yx`

**影响文件**: 新建 `masking.py`, `registry.py`

---

### C11: 双重 Base 声明

- **文件**: `src/models/consumer.py:17` vs `src/core/database.py:29`
- **问题**: 两个独立 `declarative_base()`，`create_all()` 或 Alembic 可能遗漏一组表
- **修复方案**:
  1. 统一使用 `database.py` 的 Base
  2. `consumer.py` 改为 `from ..core.database import Base`
  3. `bot.py` 改为 `from ..core.database import Base`
  4. **此为 M14 模型拆分的前置条件**

**影响文件**: `consumer.py`, `bot.py`, `database.py`（不变）

---

### H01: 黑名单式注入检测

- **文件**: `src/core/security.py:204-228`
- **问题**: 仅 9 个模式的黑名单，编码/大小写变体即可绕过，给虚假安全感
- **修复方案**: 删除 `validate_input` 方法，依赖 SQLAlchemy 参数化查询 + 输出层 `html.escape`

**影响文件**: `security.py`, 所有调用 `validate_input` 的文件

---

### H02: API Key 在 to_dict() 泄露

- **文件**: `src/models/consumer.py:141`
- **修复方案**:
  1. `to_dict()` 默认返回脱敏 `api_key_preview`
  2. 新增 `to_admin_dict()` 供管理端点使用
  3. 使用 C10 的 `mask_api_key` 工具

**影响文件**: `consumer.py`, `registry.py`, `consumers.py`

---

### H03: update_consumer 无字段白名单（Mass Assignment）

- **文件**: `src/core/registry.py:150-170`
- **当前代码**: `setattr(consumer, key, value)` 任意属性可改
- **修复方案**: 改为白名单 `UPDATABLE_FIELDS = {"name", "description", "webhook_url", "owner_name", "owner_email", "contact_info"}`

**影响文件**: `registry.py`, `consumers.py`

---

### H04: 速率限制 Redis 不可用时放行

- **文件**: `src/core/security.py:95-96, 144`
- **修复方案**: Redis 不可用时使用内存降级计数器，而非直接 `return True`

**影响文件**: `security.py`, `.env.example`

---

### H05: 请求体无 Pydantic 验证

- **文件**: `src/api/v1/consumers.py`, `messages.py`, `gateway.py`
- **修复方案**: 为每个端点定义 Pydantic BaseModel，添加字段约束

**影响文件**: `consumers.py`, `messages.py`, `gateway.py`

---

### H06: get_consumer_stats 引用未导入 Message

- **文件**: `src/core/registry.py:326`
- **修复方案**: `Message` → `SentMessage`

**影响文件**: `registry.py`

---

### Phase 0 实施顺序

```
优先级 1（远程可利用，可并行）:
  C01 凭证硬编码
  C02 Admin Token 统一
  C05 JWT 弱密钥
  C06 Watchdog 零认证

优先级 2（数据保护）:
  C11 双重 Base 统一   ← M14 前置条件
  C03 API Secret 哈希
  C07 Bot Secret 加密
  C10 通知脱敏

优先级 3（加固，可并行）:
  H01 删除黑名单检测
  H02 to_dict 脱敏
  H03 字段白名单
  H04 速率限制降级
  H05 Pydantic 验证
  H06 Message 引用修复
```

---

## 二、重复/冗余代码清理方案

### 2.1 确认删除的死代码文件（5 个）

| # | 文件路径 | 行数 | 删除理由 | 依赖验证 |
|---|----------|------|----------|----------|
| 1 | `src/utils/retry.py` | 71 | 零 import 引用；实际版本在 `feishu/utils/retry.py` | ✅ 无生产依赖 |
| 2 | `src/utils/error_recovery.py` | 114 | 零 import 引用 | ✅ 无生产依赖 |
| 3 | `src/utils/reconnect_manager.py` | 103 | 零 import 引用 | ✅ 无生产依赖 |
| 4 | `src/mcp/gateway_tools.py` | 435 | 仅被 tests/examples 引用；已迁移到 `mcp_server.py + tools/` | ✅ 无生产依赖 |
| 5 | `src/mcp/mcp_server.py.backup_20260311` | - | 残留备份文件 | ✅ 无依赖 |

**预期净减少**: ~723 行代码 + 1 个备份文件

### 2.2 需要更新引用的测试/示例文件

| 文件 | 当前引用 | 修复方案 |
|------|----------|----------|
| `examples/test_mcp_connection.py` | `from src.mcp.gateway_tools import ...` | 改为从 `src/mcp/tools/` 导入，或标记过时后删除 |
| `tests/test_mcp.py` | `from src.mcp.gateway_tools import ...` | 更新导入路径到新架构模块 |
| `tests/test_integration.py` | `from src.mcp.gateway_tools import ...` | 更新导入路径到新架构模块 |

### 2.3 src/utils/ 目录清理后状态

删除 3 个死代码文件后，`src/utils/` 仅保留：
- `attachment_manager.py` — 附件管理器（需确认是否有活跃引用）
- `__init__.py` — 需移除已删除模块的重导出

### 2.4 清理实施步骤

```bash
# Step 1: 验证（不修改代码）
grep -rn "from src.utils.retry import" src/ --include="*.py"
grep -rn "from src.utils.error_recovery import" src/ --include="*.py"
grep -rn "from src.utils.reconnect_manager import" src/ --include="*.py"
grep -rn "gateway_tools\|GatewayTools" src/ tests/ examples/ --include="*.py"
grep -rn "attachment_manager\|AttachmentManager" src/ --include="*.py"

# Step 2: 更新依赖方（先改引用再删文件）
# 更新 tests/ 和 examples/ 中的导入

# Step 3: 删除文件
git rm src/utils/retry.py
git rm src/utils/error_recovery.py
git rm src/utils/reconnect_manager.py
git rm src/mcp/gateway_tools.py
rm src/mcp/mcp_server.py.backup_20260311

# Step 4: 验证
python -m py_compile src/utils/__init__.py
pytest tests/ --collect-only  # 确认导入不报错

# Step 5: 提交
git commit -m "chore: 移除 5 个死代码文件"
```

---

## 三、M14: consumer.py 模型拆分方案

### 3.1 现状

`src/models/consumer.py` 共 527 行，包含 6 个模型类：

| 模型类 | 行范围 | 行数 | 职责域 |
|--------|--------|------|--------|
| Consumer | 19-155 | ~137 | 消费者核心实体 |
| ReceivedMessage | 158-253 | ~96 | 接收消息 |
| SentMessage | 255-364 | ~110 | 发送消息 |
| Message（别名） | 368 | 1 | `Message = SentMessage` |
| Notification | 371-435 | ~65 | 通知 |
| AuditLog | 438-495 | ~58 | 审计日志 |
| ConsumerBotMapping | 498-527 | ~31 | 消费者-机器人映射 |

### 3.2 重复字段分析

ReceivedMessage 与 SentMessage 共享 **17 个完全相同的字段**和 **4 个相同方法**：

**重复字段**: id, message_id, consumer_id, bot_id, message_type, content, raw_content, sender_id, status, retry_count, max_retries, error_message, created_at, sent_at, ip_address, user_agent, request_id

**重复复合索引**: (consumer_id, status), (bot_id, created_at), (status, created_at)

**重复方法**: mark_as_failed, can_retry, increment_retry, to_dict

**ReceivedMessage 独有**: chat_id, thread_id, delivered_at
**SentMessage 独有**: target_chat_id, target_thread_id, parent_id, feishu_message_id, feishu_msg_key, message_metadata

### 3.3 前置条件

**必须先完成 C11（双重 Base 统一）**，所有新文件统一 `from ..core.database import Base`。

### 3.4 拆分后目标文件结构

```
src/models/
├── __init__.py              # 统一导出（兼容层）
├── consumer.py              # Consumer 模型（精简版，~150 行）
├── received_message.py      # ReceivedMessage（~100 行）
├── sent_message.py          # SentMessage + Message 别名（~120 行）
├── notification.py          # Notification（~70 行）
├── audit_log.py             # AuditLog（~65 行）
├── consumer_bot_mapping.py  # ConsumerBotMapping（~35 行）
└── bot.py                   # Bot, Chat（已有，仅改 Base 导入）
```

### 3.5 兼容性保障（关键）

**零破坏性变更**：在 `consumer.py` 末尾添加重导出，所有现有 `from src.models.consumer import X` 语句无需修改：

```python
# consumer.py 末尾 — 向后兼容重导出
from .received_message import ReceivedMessage      # noqa: F401
from .sent_message import SentMessage, Message     # noqa: F401
from .notification import Notification             # noqa: F401
from .audit_log import AuditLog                    # noqa: F401
from .consumer_bot_mapping import ConsumerBotMapping  # noqa: F401
```

同时 `src/models/__init__.py` 也统一导出所有模型。

### 3.6 已知依赖清单（全部兼容）

| 导入语句 | 文件 | 拆分后兼容 |
|----------|------|:---:|
| `from ..models.consumer import Consumer, SentMessage, Notification, AuditLog` | `src/core/registry.py` | ✅ |
| `from ..models.consumer import Consumer, AuditLog` | `src/core/security.py` | ✅ |
| `from ..models.consumer import ReceivedMessage as PGMessage` | `src/core/message_bus.py` | ✅ |
| `from ..models.consumer import ReceivedMessage as PGMessage` | `src/processors/base_rpa.py` | ✅ |
| `from .consumer import Base` | `src/models/bot.py` | ✅ (改为 database) |
| 多个测试文件 import 各种模型类 | `tests/` | ✅ |

### 3.7 逐步迁移路径

```
阶段 A: Base 统一（对应 C11）
  ├─ consumer.py: Base = declarative_base() → from ..core.database import Base
  ├─ bot.py: from .consumer import Base → from ..core.database import Base
  ├─ 运行全部测试
  └─ 提交: "fix(C11): 统一 Base 到 database.py"

阶段 B: 创建新文件（纯新增）
  ├─ 创建 received_message.py / sent_message.py / notification.py / audit_log.py / consumer_bot_mapping.py
  ├─ 更新 __init__.py 添加新模块导出
  ├─ 运行全部测试
  └─ 提交: "refactor(M14): 创建拆分后的模型文件"

阶段 C: 精简 consumer.py
  ├─ 从 consumer.py 删除已迁移的类定义
  ├─ 末尾添加向后兼容重导出
  ├─ 运行全部测试
  └─ 提交: "refactor(M14): 精简 consumer.py，保留兼容重导出"

阶段 D: 可选 — 逐步更新下游导入（跨多个 PR）
  └─ 最终移除 consumer.py 中的兼容重导出
```

### 3.8 风险与缓解

| 风险 | 缓解措施 |
|------|----------|
| SQLAlchemy 重复表注册 | 阶段 B+C 合并为原子提交，避免新旧同时定义 |
| relationship 字符串解析失败 | 共享同一 Base.metadata，字符串类名可跨模块解析 |
| Alembic 检测到表变更 | 拆分不改表结构，验证 autogenerate 生成空迁移 |

### 3.9 验证清单

```bash
python -c "from src.models.consumer import Consumer, ReceivedMessage, SentMessage"
python -c "from src.models.received_message import ReceivedMessage"
python -c "from src.models import Consumer, ReceivedMessage, SentMessage, Bot"
python -c "from src.core.database import Base; print(sorted(Base.metadata.tables.keys()))"
pytest tests/ -x --tb=short
alembic revision --autogenerate -m "verify_no_changes"  # 应生成空迁移
```

---

## 四、新建文件与环境变量汇总

### 4.1 新建文件

| 文件路径 | 来源 | 用途 |
|----------|------|------|
| `src/core/auth.py` | 新建 | 统一 admin token 认证依赖 |
| `src/core/crypto.py` | 新建 | Fernet 对称加密工具 |
| `src/core/masking.py` | 新建 | 敏感数据脱敏工具 |
| `src/models/received_message.py` | 从 consumer.py 拆出 | ReceivedMessage 模型 |
| `src/models/sent_message.py` | 从 consumer.py 拆出 | SentMessage + Message 别名 |
| `src/models/notification.py` | 从 consumer.py 拆出 | Notification 模型 |
| `src/models/audit_log.py` | 从 consumer.py 拆出 | AuditLog 模型 |
| `src/models/consumer_bot_mapping.py` | 从 consumer.py 拆出 | ConsumerBotMapping 模型 |
| `scripts/migrate_secrets.py` | 新建 | 凭证哈希化/加密迁移脚本 |

### 4.2 必须设置的环境变量

| 变量名 | 用途 | 是否必须 | 关联修复 |
|--------|------|----------|----------|
| `MCP_CLIENT_API_KEY` | MCP CLI 客户端 API Key | 必须 | C01 |
| `MCP_CLIENT_API_SECRET` | MCP CLI 客户端 API Secret | 必须 | C01 |
| `ADMIN_TOKEN` | 管理员接口认证令牌 | 必须 | C02 |
| `JWT_SECRET_KEY` | JWT 签名密钥（≥32 字符） | 必须 | C05 |
| `ENCRYPTION_KEY` | Fernet 对称加密密钥 | 必须 | C07 |
| `RATE_LIMIT_FAIL_OPEN` | Redis 不可用时是否放行 | 可选（默认 false） | H04 |

---

**报告完成时间**: 2026-03-16
**报告版本**: v1.0
**审核状态**: 待用户审核确认后执行
