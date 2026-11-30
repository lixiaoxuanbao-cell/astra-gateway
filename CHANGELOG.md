# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **恢复出厂重建指引**：`docs/ops/factory_reset_recovery_guide.md`（8 阶段全流程：依赖→仓库→.env→DB 恢复→服务→Claude Code/hooks/MCP→Antigravity→验证，含坑位速查）；备份包含 agent 入口手册 `AGENT_RECOVERY_GUIDE.md`
- **Claude Code hooks 脚本入库**：`scripts/claude_hooks/`（6 个在用脚本 + README 安装说明；仓库版凭证改 `ASTRA_API_KEY/SECRET` 环境变量，不含明文密钥）

### Changed

- **CLI worker 异步化**：`execute_cli` → `execute_cli_async`
- **全量代码格式化**：black/isort 127 文件 + autoflake 清理未用导入

### Removed

- **ReplyCaptureService 回复捕获链路退役**（约 6800 行）：删除独立服务、`SessionCaptureQueue`/`SessionWorker`、`RPAReplyCapture`、`CaptureTask` 模型、`capture_config`/`capture_retry_policy`、`scripts/reply_capture/`、6 个相关测试文件与 3 篇设计文档。回复推送统一由 `~/.claude/hooks/transcript_watcher.py` hook 实时完成。`capture_tasks` 表及其迁移暂保留，待专门迁移 drop

### Fixed

- **CI 流水线**：Python 3.9→3.11（mcp>=0.9.0 要求）、新增 PostgreSQL 15 service、flake8 配置（88 列基线）、mypy sqlalchemy 插件 + 基线化；951 测试全绿
- **MCP notification 协议**：不再对无 id 的 JSON-RPC notification 返回 error 响应
- **locator 会话测试**：mock System Events 按键权限预检，消除 osascript 环境依赖

---

## [4.0.0] - 2026-04-01

### Added - CLI Worker 实现

- **CLI Worker 完整实现**（`cli_worker.py`）：`claude -p` CLI 模式处理消息，替代 RPA 剪贴板注入
- **消费者模式切换脚本**（`switch_consumer_mode.sh`）
- **CLI Worker 测试**与研究文档

### Fixed

- 代码审查发现的问题修复
- 测试更新以匹配 CLI worker 实现

---

## [3.3.2] - 2026-03-31

### Added

- **macOS 架构强制**：start_all.sh 添加 `arch -arm64` 前缀，解决登录项启动时可能以 x86_64 (Rosetta) 模式运行的问题
- **RPA 自启动脚本**：scripts/autostart/start_rpa.sh，用于 macOS 登录项自动启动 RPA 服务

---

## [3.3.1] - 2026-03-29

### Added

- **Resume 前置检查**：Claude Code RPA 启动前检查 CSID jsonl 文件存在性，避免无效注入

### Fixed

- **consumers/messages API**：修复 SQLAlchemy `and_()` 作用域错误，条件组合逻辑正确

### Changed

- **注入顺序调整**：用户输入置顶，系统提示随后，优化对话体验

---

## [3.3.0] - 2026-03-26

### Added - Bot 管理重构 (Phase 5-6) + Gateway Session 统一

- **Bot.config 统一**：使用 Bot 表作为单一数据源，移除 consumer_bot_bindings 表
- **Direction 字段**：capability → direction，值为 'receive'（单向接收）或 'both'（双向通讯）
- **GatewaySession 增强**：新增 session_id, pid, process_name, last_heartbeat 字段
- **ConsumerResolver 3层解析**：Session → Bot.owner_consumer_id → is_default
- **ChatIdResolver 4层解析**：Session → Bot.default_chat_id → Config → is_default
- **SessionStore**：会话管理统一接口，支持 session_id 生成
- **Processors 目录重组**：claude_code/ 和 antigravity/ 作为独立模块
- **迁移脚本**：008-012（添加会话表、移除绑定表）
- **服务管理工具**：重写 start_all.sh，支持 kill-all、logs、防重复注入检查

### Changed

- **Bot 字段**：owner_consumer_id 替代 consumer_id 字段
- **API**：删除 src/api/v1/bindings.py 整个模块
- **MCP 工具**：更新 bot_tools，移除 binding 相关功能
- **RPA**：claude_code_rpa/ → claude_code/，antigravity_ide_rpa/ → antigravity/
- **日志**：start_all.sh 统一管理所有服务日志

### Fixed

- **消息重复注入**：start_all.sh 启动前检查多实例，防止重复拉取
- **session_id 缺失**：修复 websocket_client 中 session_id 设置失败问题
- **进程残留**：kill-all 强制清理所有相关进程

### Removed

- **ConsumerBotBinding 模型**：整个模块删除
- **ConsumerBotMapping 模型**：删除（已废弃）
- **bindings API**：删除 RESTful 和 MCP 绑定管理接口
- **重复脚本**：4 个独立启动脚本移到 scripts/.deprecated/

---

## [3.2.0] - 2026-03-22

### Added - Bot 管理重构 (Phase 1-4)

- **两层 Bot 管理模型**：Bot 注册层（渠道、凭证、连接方式、能力）+ Consumer-Bot 绑定层（per-chat-row 绑定、会话级默认）
- **BotService 统一服务层**：替代 allowed_bots + consumer_bot_mappings + bot_config.json 三源配置
- **ConsumerBotBinding ORM 模型**：consumer_bot_bindings 表，支持 consumer-bot-chat 三元组唯一约束
- **Bot/Chat ORM 模型重写**：对齐迁移脚本 002，修复 SQLAlchemy metadata 保留字冲突
- **Bot 管理 API**：5 个 RESTful 端点（CRUD + 搜索）
- **绑定管理 API**：5 个端点（创建/列表/默认/更新/删除）
- **Bot 管理 MCP 工具**：9 个工具（register_bot, list_bots, get_bot, update_bot, delete_bot, bind/unbind, list_bindings, set_default_chat）
- **Alembic 迁移基础设施**：alembic.ini + env.py + 3 个迁移脚本（004/005/006）
- **Consumer 智能识别**：BotService._resolve_consumer_id() 支持 name → consumer_id 自动解析

### Fixed

- **附件去重碰撞**：file_key[:8] 对所有飞书图片相同（img_v3_0），改为提取 UUID 段作为唯一标识
- **附件下载静默丢弃**：local_path 为空时不再跳过，输出「附件下载失败」提示行
- **视频/音频下载失败**：飞书 GetMessageResource API type 参数只接受 image/file，video/audio 统一映射为 file
- **RPA 消息拉取失败**：consumer name 与 consumer_id 不匹配，BotService 增加 name-based lookup
- **MCP register_consumer 返回 hashed secret**：改为返回明文 _plain_api_secret

### Security

- **API 异常信息泄露**：bindings.py 5 处 500 错误不再返回内部异常详情
- **API Key 日志脱敏**：mcp_server.py 使用 mask_api_key() 替代明文记录

### Changed

- **DEFAULT_BOT_ID 消除**：移除所有硬编码，改为数据库查询
- **9 处 "astra" 硬编码消除**：websocket_client, message_processor, gateway 等
- **ChannelConfig 数据库优先**：_load_config() 优先从 DB 加载，fallback 到 JSON

### Removed

- **ConsumerBotMapping 引用清理**：从 models/__init__.py 和 consumer.py 移除（模型文件保留供迁移引用）
- **废弃 async load_from_database()**：channel_config.py 中已无调用方
- **未使用 import 清理**：registry.py（timedelta, or_, uuid, secrets）、sender_service.py（MessageType, ChannelCode）
- **attachment_manager.py 删除**：职责已迁移到 attachment_downloader.py

## [3.1.0] - 2026-03-17

### Security (Phase 0 安全重构)

- **C01+C05**: 凭证硬编码修复，敏感信息移至环境变量
- **C02**: Admin Token 统一认证机制
- **C03+C07**: API Secret bcrypt 哈希存储 + 加密存储
- **C06**: Watchdog 端点添加认证保护
- **C10+H02+H03**: 日志脱敏 + IP 白名单
- **C11+H06**: Base 模块统一 + 引用修复
- **H01+H04+H05**: 安全加固措施（CORS、Headers、Rate Limit）
- 死代码清理（passlib 依赖移除）

### Fixed

- **MCP 卡片 JSON 解析**：修复 `isinstance(content, dict)` 对 JSON 字符串始终返回 False 的问题，添加 `json.loads()` 预解析
- **MCP 进程稳定性**：修复 `auth.py` 模块级 RuntimeError 导致进程启动崩溃，改为延迟验证
- **MCP 进程错误处理**：添加 `__main__.py` 异常捕获 + stderr/文件双日志
- **MCP 凭证认证**：修复明文 api_secret 与 bcrypt.checkpw() 不匹配问题，更新数据库为哈希值
- **REST API 真实发送**：替换模拟 `mark_as_sent()` 为 SenderService 实际调用（text/card/file 路由）
- **REST API 认证异常**：拆分 `except Exception` 为 HTTPException/RuntimeError/Exception 分级处理
- **REST API 卡片 sanitize 顺序**：修复 `sanitize_input` 将 `"` 转为 `&quot;` 导致 JSON 解析失败，改为先解析 JSON 再 sanitize
- **REST API retry 端点**：同步修复真实发送逻辑
- **Gateway 启动初始化**：修复 `lifespan` 未调用 `SenderService.initialize_from_config()` 导致 "bot not found"
- **PostToolUse Hook**：修复内容提取路径不匹配（添加 `tool_response.stdout` 路径）

### Changed

- **服务品牌重命名**：Feishu Gateway → Astra Gateway（标题、描述、健康检查、启动日志）
- **MCP 服务器配置**：`.claude.json` 改为显式环境变量传递（替代 `bash -c source .env`）
- **版本号**：3.0.5 → 3.1.0

## [3.0.5] - 2026-03-14

### Added

- 多渠道架构设计（Feishu/DingTalk/WeCom）
- SenderService 单例模式 + bot_config.json 配置
- ChannelSender 抽象基类 + FeishuSender 实现

### Fixed

- 照片/视频/文件处理问题
- 消息重复注入问题

## [0.2.0] - 2026-03-03

### Added - MCP Native Integration

- MCP Server 实现（JSON-RPC 2.0 + stdio 传输）
- 5 个核心 MCP 工具（register_consumer, send_message, get_status, get_consumer_info, validate_access）
- 双模架构：MCP → AI Agents, REST API → 管理面板

## [0.1.0] - 2026-02-26

### Added

- 初始项目结构
- REST API 框架
- 消息处理基础设施
- Consumer 注册系统
- 安全管理模块
