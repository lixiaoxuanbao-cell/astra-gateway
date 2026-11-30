# RPA Processors

RPA（Robotic Process Automation）桥接器，用于将消息注入到目标 IDE。

## 目录结构

```
src/processors/
├── base_rpa.py              # RPA 基类（核心轮询和注入逻辑）
├── message_merger.py        # 消息合并工具（处理分段消息）
├── path_assembler.py        # 路径组装工具
├── claude_code_rpa/         # Claude Code 消费者
│   ├── __main__.py          # 入口文件
│   ├── claude_locator.py    # Claude Code 窗口定位（AppleScript）
│   ├── injector.py          # AppleScript 注入器
│   └── session_capture.py   # 会话捕获和消息合并
└── antigravity_ide_rpa/     # Antigravity IDE 消费者
    ├── __main__.py          # 入口文件
    └── locator.py           # Antigravity IDE 窗口定位
```

## 架构设计

### BaseRpa 基类

`base_rpa.py` 提供核心功能：
- **消息轮询**：从 `received_messages` 表查询待处理消息
- **权限隔离**：通过 `bot_id` 实现消费者-机器人映射
- **消息注入**：调用子类的 `inject_message()` 方法
- **状态管理**：更新消息处理状态，避免重复处理

### 消费者实现

每个消费者继承 `BaseRpa`，实现特定 IDE 的注入逻辑：

#### Claude Code RPA

**文件**: `claude_code_rpa/__main__.py`

**功能**：
- 继承 `BaseRpa` 基类
- 实现 `inject_message()` 方法，使用 AppleScript 注入
- 使用 `claude_locator.py` 定位 Claude Code 窗口
- 使用 `injector.py` 执行 AppleScript 注入
- 使用 `session_capture.py` 捕获会话上下文

**启动方式**：
```bash
# 直接启动
python -m src.processors.claude_code_rpa

# 通过 RPA Manager 启动
python scripts/rpa_manager.py start claude_code
```

#### Antigravity IDE RPA

**文件**: `antigravity_ide_rpa/__main__.py`

**功能**：
- 继承 `BaseRpa` 基类
- 实现 `inject_message()` 方法，使用 AppleScript 注入
- 使用 `locator.py` 定位 Antigravity IDE 窗口

**启动方式**：
```bash
# 直接启动
python -m src.processors.antigravity_ide_rpa

# 通过 RPA Manager 启动
python scripts/rpa_manager.py start antigravity_ide
```

## 使用方法

### 1. 配置消费者-机器人映射

```sql
INSERT INTO consumer_bot_mappings (consumer_name, bot_id) VALUES
('claude_code', 'astra'),
('antigravity_ide', 'ops');
```

### 2. 启动消费者服务

```bash
# 启动 Claude Code 消费者
python scripts/rpa_manager.py start claude_code

# 启动 Antigravity IDE 消费者
python scripts/rpa_manager.py start antigravity_ide

# 查看状态
python scripts/rpa_manager.py status
```

### 3. 发送测试消息

```python
from src.services.sender_service import get_sender_service, SendMessage, MessageType

sender = get_sender_service()
sender.initialize()

# 发送消息到 Claude Code（映射到 astra 机器人）
msg = SendMessage(
    message_type=MessageType.TEXT,
    content="Hello from RPA!"
)
result = sender.send('astra', msg)
```

## 消息处理流程

```
飞书消息 → received_messages 表 → BaseRpa 轮询
    ↓
根据 bot_id 筛选消息 → inject_message() → AppleScript 注入
    ↓
更新消息状态为已处理 → IDE 显示消息
```

## 权限隔离

- 每个消费者只查询映射到自己的 `bot_id` 的消息
- 通过 `consumer_bot_mappings` 表动态配置映射关系
- 消息处理后会标记为 `processed`，避免重复处理

## 状态管理

消息状态流转：
- `pending` → 待处理
- `processing` → 处理中
- `processed` → 已处理
- `failed` → 处理失败

## 工具模块

### message_merger.py

合并分段的消息内容，处理飞书消息的分段显示。

### path_assembler.py

组装文件路径，处理相对路径和绝对路径转换。

## 相关文档

- [RPA Manager 使用指南](../../scripts/README.md)
- [数据库架构](../../docs/DATABASE_SCHEMA.md)
- [用户使用手册](../../docs/USER_GUIDE.md)
