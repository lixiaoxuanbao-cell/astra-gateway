---
title: 多模态消息接收功能实施计划
source: docs/plans/multimodal_reception_plan.md
type: design
status: active
version: "1.1"
created: 2026-03-18
updated: 2026-03-18
owner: astra
project: astra_gateway
---

# 多模态消息接收功能实施计划

## 概述

当前系统存在 5 个架构断连点，导致飞书发送的图片、文件、音频、视频等非文本消息无法被完整接收和处理。本计划分三个优先级阶段修复这些断连，打通从 WebSocket 接收到 RPA 注入的完整多模态消息管线。

## 架构现状分析

### 数据流（当前状态）

```
飞书消息 → WebSocket → _parse_attachments() → UnifiedMessage(含附件元数据)
                                                        │
                                                        ▼
                                            message_callback(unified_msg)
                                                        │
                                                        ▼
                                            ReceivedMessage 写入 PostgreSQL
                                            ⚠️ content = {"text": "..."}
                                            ⚠️ 无 attachments 字段
                                                        │
                                                        ▼
                                            BaseRPABridge.get_unprocessed_messages()
                                            ⚠️ msg.content.get('text', '')
                                            ⚠️ 附件信息完全丢失
```

### 断连点清单

| # | 位置 | 问题 | 影响 |
|---|------|------|------|
| D1 | websocket_client.py:453-504 | _parse_attachments() 只解析元数据不下载 | 附件文件未落盘 |
| D2 | message_processor.py:404-524 | 下载代码存在但未接入主流程 | 死代码 |
| D3 | base_rpa.py:112 | 只提取 content.get('text', '') | RPA 看不到附件 |
| D4 | websocket_client.py:764-767 | 轮询跳过无文本消息 | 纯图片/文件消息被丢弃 |
| D5 | received_message.py | 无附件字段 | 无法持久化附件信息 |

### 目标数据流

```
飞书消息 → WebSocket → _parse_attachments() → AttachmentDownloader.download()
                                                        │
                                                        ▼
                                            UnifiedMessage(含附件本地路径)
                                                        │
                                                        ▼
                                            ReceivedMessage 写入 PostgreSQL
                                            content = {"text": "...", "attachments": [...]}
                                            has_attachments = True
                                                        │
                                                        ▼
                                            BaseRPABridge.get_unprocessed_messages()
                                            text + 附件路径信息一起注入
```

## 实施步骤

### Phase 0: 数据层 + 下载服务（P0，其他阶段依赖此阶段）

#### 步骤 1: ReceivedMessage 模型添加附件字段

**文件**: src/models/received_message.py

**变更**:
- 添加 `attachments` 字段（JSON 类型，默认 `[]`）
- 添加 `has_attachments` 字段（Boolean 类型，默认 `False`）
- 更新 `to_dict()` 方法输出这两个新字段

**数据库迁移**: 需要创建 Alembic 迁移脚本

**风险**: 低 — 新增字段有默认值，不影响现有数据

#### 步骤 2: 创建 AttachmentDownloader 服务

**新文件**: src/services/channels/feishu/attachment_downloader.py

**设计**: 从 message_processor.py:404-524 提取下载逻辑，封装为独立服务。

**核心接口**:
- `download_attachments(attachments, message_id, bot_name) -> List[Attachment]`
- `_download_single(file_key, file_type, message_id, bot_name) -> Optional[Path]`

**存储目录结构**:
```
data/attachments/
├── images/
│   └── 20260318/
├── files/
├── audio/
└── video/
```

**风险**: 中 — 需要正确处理 Lark API 认证和文件 I/O 异常

#### 步骤 3: 将 AttachmentDownloader 接入 WebSocket handler

**文件**: src/services/channels/feishu/websocket_client.py

**变更**:
- 构造函数添加 attachments_dir 参数，初始化 AttachmentDownloader
- make_handler() 闭包中添加下载调用
- 新增 _download_and_update() 方法（不可变，创建新 UnifiedMessage）

**附件路径文本生成**（参考旧版 feishu_bridge 逻辑）:

下载完成后，为每种附件类型生成描述文本并拼入 UnifiedMessage 的 text 字段，确保即使下游组件（如 RPA）只读取 text 也能获取附件路径：

```
图片 → [图片消息] 已保存到: /abs/path/image.jpg
文件 → [文件消息] report.pdf 已保存到: /abs/path/report.pdf
音频 → [音频消息] 已保存到: /abs/path/audio.ogg
视频 → [视频消息] 已保存到: /abs/path/video.mp4
```

实现方式：在 `_download_and_update()` 中，遍历已下载附件列表，按类型映射生成描述行，追加到原始 text 末尾（换行分隔）。若原始 text 为空，则描述文本即为完整 text 内容。

**风险**: 中 — 下载耗时可能阻塞 WebSocket 事件处理线程

#### 步骤 4: 持久化层连接附件数据

**文件**: message_callback 的实际实现位置

**变更**: 写入 ReceivedMessage 时序列化附件信息

**风险**: 低 — 增量修改，content JSON 结构向后兼容

### Phase 1: 消息缓冲 + RPA 消费端 + 轮询修复

#### 步骤 5: 消息缓冲区（附件与文本指令合并）

**新文件**: src/services/message_buffer.py

**背景**: 用户常见操作模式是先发送附件（图片/文件），随后几秒内再发送一条文本指令（如"分析这张图""翻译这个文件"）。若不做缓冲，附件和指令会被拆为两条独立消息处理，导致 Claude Code 无法将附件与指令关联。

**核心逻辑**（参考旧版 `core/message_buffer.py`）:
- 缓冲键：`(chat_id, sender_id)` 按用户隔离
- 缓冲类型：`IMAGE`, `FILE`, `AUDIO`, `VIDEO`, `MERGE_FORWARD`
- 缓冲时长：15 秒（`BUFFER_TIMEOUT = 15`）
- 合并规则：15 秒内同一用户发来文本消息 → 合并为 `{附件描述}\n\n[指令] {用户文本}`
- 超时处理：超时则单独保存附件消息（无指令）
- 实现位置：在消息入库前（WebSocket handler 层）

**接口设计**:

```python
class MessageBuffer:
    def __init__(self, buffer_timeout: int = 15, save_callback: Callable):
        """buffer_timeout: 缓冲等待时间（秒）, save_callback: 到期后的保存回调"""

    def add(self, message: UnifiedMessage, bot_name: str) -> Optional[UnifiedMessage]:
        """添加消息到缓冲区，如果是文本消息且有匹配的缓冲附件则立即合并返回"""

    def _cleanup_expired(self):
        """守护线程每 5 秒清理过期缓冲项"""
```

**调用时机**: 在步骤 3（WebSocket handler）的 message_callback 调用之前，先经过 MessageBuffer.add()：
- 附件消息 → 进入缓冲区等待，不立即回调
- 文本消息 → 检查是否有匹配的缓冲附件，有则合并后回调，无则直接回调
- 超时 → 守护线程触发 save_callback 保存附件消息

**风险**: 中 — 需要线程安全（使用 threading.Lock），守护线程生命周期管理

#### 步骤 6: RPA Bridge 支持附件路径注入 + tool_mode 激活

**文件**: src/processors/base_rpa.py

**变更**:
- get_unprocessed_messages() 方法提取附件信息
- process_message() 方法拼接附件路径到注入文本
- 空消息跳过逻辑：有附件的消息即使没有文字也不跳过

**tool_mode 激活修正**:

当前代码中 `start_websocket_receiver.py` 已有 `requires_tool_mode` 标志和 `TOOL_MODE_TYPES` 定义，`base_rpa.py` 也有对应分支，但 `self.message_router=None` 导致分支永远不执行。

修正方案（简化实现，不需要复杂的 message_router）：
- RPA 注入时检测 `requires_tool_mode=True`（附件消息自动设置此标志）
- 在注入文本前面加上工具使用提示，例如：`请使用 Read 工具读取以下附件文件进行分析：\n{附件路径文本}`
- Claude Code 的 Read 工具天然支持读取图片（多模态 LLM 能力），无需额外处理

```python
# base_rpa.py 注入逻辑伪代码
if message.requires_tool_mode and message.has_attachments:
    attachment_paths = "\n".join(att["local_path"] for att in message.attachments)
    inject_text = f"请使用 Read 工具读取以下附件文件进行分析：\n{attachment_paths}\n\n{original_text}"
else:
    inject_text = original_text
```

**风险**: 低 — 增量修改，不影响纯文本消息处理

#### 步骤 7: 修复轮询跳过非文本消息

**文件**: src/services/channels/feishu/websocket_client.py

**变更**: _poll_single_bot() 方法不再硬编码跳过无文本消息，检查是否有附件

**风险**: 中 — 需确认 lark_oapi SDK 具体属性名

### Phase 2: 代码清理与去重

#### 步骤 8: 消除重复的 _parse_attachments() 方法

**新文件**: src/services/channels/feishu/attachment_parser.py（纯函数）

**风险**: 低 — 纯重构，不改变行为

#### 步骤 9: 清理 FeishuMessageProcessor 死代码

**文件**: src/services/channels/feishu/message_processor.py

**方案**: 有效逻辑已提取后，标记 deprecated 或移除

## 依赖关系图

```
步骤1 (ReceivedMessage 模型)
  │
  ├──→ 步骤2 (AttachmentDownloader) ──→ 步骤3 (接入 WebSocket + 路径文本生成)
  │                                           │
  │                                           ├──→ 步骤4 (持久化连接)
  │                                           │         │
  │                                           │         └──→ 步骤5 (消息缓冲区)
  │                                           │                   │
  │                                           │                   └──→ 步骤6 (RPA Bridge + tool_mode)
  │                                           │
  │                                           └──→ 步骤7 (轮询修复)
  │
  └──→ 步骤8 (去重) ──→ 步骤9 (清理死代码)
```

## 测试策略

### 单元测试
- test_attachment_downloader.py — 下载逻辑、Lark API mock、文件 I/O 异常
- test_attachment_parser.py — 各消息类型的附件解析
- test_received_message_model.py — 新字段序列化/反序列化
- test_base_rpa_attachments.py — RPA 附件路径提取和注入、tool_mode 激活逻辑
- test_message_buffer.py — 缓冲合并、超时处理、线程安全、守护线程清理

### 集成测试
- test_ws_attachment_flow.py — WebSocket 事件 → 下载 → 路径文本生成 → 持久化完整流程
- test_polling_multimodal.py — 轮询非文本消息不被跳过
- test_buffer_merge_flow.py — 附件消息 → 缓冲 → 文本指令到达 → 合并后入库完整流程

### 成功标准
- 飞书发送图片/文件消息 → 文件下载到本地
- 下载后自动生成附件路径描述文本（如 `[图片消息] 已保存到: /path`）
- ReceivedMessage 表正确存储附件元数据
- 附件消息进入 15 秒缓冲，后续文本指令能正确合并
- 缓冲超时后附件消息单独保存（无指令）
- RPA Bridge 注入文本包含附件本地路径信息
- tool_mode 激活时注入文本包含 Read 工具使用提示
- 轮询模式不再跳过非文本消息
- 纯文本消息处理行为不变（向后兼容）
- 单元测试覆盖率 >= 80%

## 风险与缓解

| 风险 | 级别 | 缓解措施 |
|------|------|----------|
| 大文件下载阻塞 WebSocket | 中 | P0 同步可接受；未来可改异步队列 |
| Lark API Token 过期 | 中 | SDK 自动刷新 token |
| 消息缓冲区线程安全 | 中 | 使用 threading.Lock 保护共享状态，守护线程设为 daemon 自动退出 |
| 缓冲合并时序错误 | 中 | 严格按 (chat_id, sender_id) 隔离，超时后立即清理 |
| 磁盘空间不足 | 低 | 定期清理 + 监控 |
| 数据库迁移失败 | 低 | 新字段有默认值，可安全回滚 |

## 工作量估算

| 阶段 | 预计工时 | 文件变更数 |
|------|----------|-----------|
| P0（步骤 1-4） | 5-7h | 4 文件（1 新建 + 3 修改 + 1 迁移） |
| P1（步骤 5-7） | 4-6h | 3 文件（1 新建 + 2 修改） |
| P2（步骤 8-9） | 1-2h | 3 文件（1 新建 + 2 修改） |
| 测试编写 | 4-5h | 5-7 测试文件 |
| **总计** | **14-20h** | |
