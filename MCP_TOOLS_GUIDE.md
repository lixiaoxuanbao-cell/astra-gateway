---
title: MCP 工具使用指南
source: MCP_TOOLS_GUIDE.md
type: core
status: active
version: "2.0"
created: 2024-12-01
updated: 2026-03-09
owner: astra
project: astra_gateway
---

# MCP 工具使用指南

## 概述

Astra Gateway 提供 Model Context Protocol (MCP) 工具集，支持 AI 助手直接操作网关功能。通过 MCP，您可以：

- 注册和管理 Consumer
- 发送各类消息到飞书
- 发布 Markdown 文档
- 查看网关状态

## MCP Server 启动

### 使用命令行启动

```bash
# 启动 MCP Server
python -m src.mcp
```

### 使用配置文件启动

创建 `mcp_config.json`：

```json
{
  "name": "feishu-gateway",
  "version": "1.0.0",
  "port": 8001,
  "log_level": "INFO"
}
```

```bash
python -m src.mcp --config mcp_config.json
```

## 可用工具

### 1. register_consumer

注册新的消费者到网关。

**参数**：

- `name` (string, 必需): 唯一的消费者名称
- `type` (string, 必需): 消费者类型
  - `webhook`: Webhook 类型
  - `skill_radar`: 技能雷达
  - `feed_bot_a`: 新闻雷达
- `owner_name` (string, 必需): 所有者姓名
- `owner_email` (string, 必需): 所有者邮箱
- `description` (string, 可选): 描述
- `webhook_url` (string, 可选): Webhook URL
- `allowed_bots` (array, 可选): 允许使用的机器人列表
- `permissions` (array, 可选): 权限列表
- `rate_limit` (integer, 可选): 速率限制（消息数/分钟）

**使用示例**：

```json
{
  "method": "tools/call",
  "params": {
    "name": "register_consumer",
    "arguments": {
      "name": "my-service",
      "type": "webhook",
      "owner_name": "John Doe",
      "owner_email": "john@example.com",
      "webhook_url": "https://my-service.com/webhook",
      "allowed_bots": ["astra", "ops"],
      "permissions": ["send_message", "receive_message"],
      "rate_limit": 60
    }
  }
}
```

**响应示例**：

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "success": true,
    "data": {
      "id": 1,
      "name": "my-service",
      "api_key": "sk_xxx",
      "api_secret": "sk_xxx",
      "created_at": "2026-03-09T10:00:00Z"
    }
  }
}
```

### 2. send_message

通过网关发送消息。

**参数**：

- `api_key` (string, 必需): API 密钥
- `api_secret` (string, 必需): API 密钥
- `bot_id` (string, 必需): 机器人 ID
- `message_type` (string, 必需): 消息类型
  - `text`: 文本消息
  - `card`: 卡片消息
  - `file`: 文件消息
- `content` (object/string, 必需): 消息内容
- `chat_id` (string, 可选): 目标聊天 ID
- `thread_id` (string, 可选): 根消息 ID
- `parent_id` (string, 可选): 父消息 ID

**文本消息示例**：

```json
{
  "method": "tools/call",
  "params": {
    "name": "send_message",
    "arguments": {
      "api_key": "sk_xxx",
      "api_secret": "sk_xxx",
      "bot_id": "astra",
      "message_type": "text",
      "content": "这是一条测试消息",
      "chat_id": "oc_xxx"
    }
  }
}
```

**卡片消息示例**：

```json
{
  "method": "tools/call",
  "params": {
    "name": "send_message",
    "arguments": {
      "api_key": "sk_xxx",
      "api_secret": "sk_xxx",
      "bot_id": "astra",
      "message_type": "card",
      "content": {
        "title": "通知",
        "content": "这是一个重要通知"
      },
      "chat_id": "oc_xxx"
    }
  }
}
```

**文件消息示例**：

```json
{
  "method": "tools/call",
  "params": {
    "name": "send_message",
    "arguments": {
      "api_key": "sk_xxx",
      "api_secret": "sk_xxx",
      "bot_id": "astra",
      "message_type": "file",
      "content": "/path/to/document.pdf",
      "chat_id": "oc_xxx"
    }
  }
}
```

### 3. publish_doc

发布 Markdown 文件为飞书文档。

**参数**：

- `api_key` (string, 必需): API 密钥
- `api_secret` (string, 必需): API 密钥
- `bot_id` (string, 必需): 机器人 ID
- `markdown_file` (string, 必需): Markdown 文件绝对路径
- `doc_title` (string, 必需): 文档标题

**使用示例**：

```json
{
  "method": "tools/call",
  "params": {
    "name": "publish_doc",
    "arguments": {
      "api_key": "sk_xxx",
      "api_secret": "sk_xxx",
      "bot_id": "astra",
      "markdown_file": "/path/to/document.md",
      "doc_title": "技术文档"
    }
  }
}
```

**响应示例**：

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {
    "success": true,
    "data": {
      "doc_url": "https://your-domain.feishu.cn/docx/xxxxx",
      "doc_id": "xxxxx"
    }
  }
}
```

### 4. get_status

获取网关健康状态和统计信息（管理员专用）。

**参数**：

- `admin_token` (string, 必需): 管理员令牌

**使用示例**：

```json
{
  "method": "tools/call",
  "params": {
    "name": "get_status",
    "arguments": {
      "admin_token": "admin_secret_token"
    }
  }
}
```

**响应示例**：

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "success": true,
    "data": {
      "gateway_status": "healthy",
      "uptime": "00:10:00",
      "consumers": {
        "total": 10,
        "active": 8
      },
      "messages": {
        "total": 5000,
        "today": 100
      },
      "bots": {
        "astra": "connected",
        "ops": "connected"
      },
      "timestamp": "2026-03-09T10:00:00Z"
    }
  }
}
```

## 与 Claude 集成

### Claude Desktop 配置

在 Claude Desktop 的配置文件中添加：

```json
{
  "mcpServers": {
    "feishu-gateway": {
      "command": "python",
      "args": ["-m", "src.mcp"],
      "env": {
        "PYTHONPATH": "/path/to/astra_gateway"
      }
    }
  }
}
```

### Claude Code 使用

```python
from claude import Claude

# 初始化 Claude
claude = Claude()

# 使用 MCP 工具
result = await claude.tools.call(
    "send_message",
    api_key="sk_xxx",
    api_secret="sk_xxx",
    bot_id="astra",
    message_type="text",
    content="Hello from Claude!",
    chat_id="oc_xxx"
)

print(result)
```

## 错误处理

### 常见错误

1. **认证失败**
   ```json
   {
     "jsonrpc": "2.0",
     "id": 1,
     "error": {
       "code": -32001,
       "message": "Authentication failed"
     }
   }
   ```

2. **参数验证错误**
   ```json
   {
     "jsonrpc": "2.0",
     "id": 1,
     "error": {
       "code": -32002,
       "message": "Invalid arguments",
       "data": {
         "errors": [
           {
             "field": "name",
             "message": "Name is required"
           }
         ]
       }
     }
   }
   ```

3. **资源不存在**
   ```json
   {
     "jsonrpc": "2.0",
     "id": 1,
     "error": {
       "code": -32003,
       "message": "Consumer not found"
     }
   }
   ```

### 错误代码

| 代码 | 描述 |
|------|------|
| -32001 | 认证失败 |
| -32002 | 参数验证错误 |
| -32003 | 资源不存在 |
| -32004 | 权限不足 |
| -32005 | 速率限制 |
| -32099 | 内部错误 |

## 最佳实践

### 1. API 密钥管理

- 使用环境变量存储 API 密钥
- 不要在代码中硬编码密钥
- 定期轮换 API 密钥

```python
import os
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv('FEISHU_API_KEY')
api_secret = os.getenv('FEISHU_API_SECRET')
```

### 2. 消息发送优化

- 使用批量发送 API 减少请求次数
- 为重要消息添加重试逻辑
- 处理异步响应

```python
import asyncio
import aiohttp

async def send_with_retry(message, max_retries=3):
    for attempt in range(max_retries):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    "http://localhost:8000/api/v1/messages",
                    json=message,
                    headers=headers
                ) as response:
                    return await response.json()
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            await asyncio.sleep(2 ** attempt)
```

### 3. Consumer 权限管理

- 遵循最小权限原则
- 定期审核权限设置
- 使用权限模板

```python
# 权限模板
PERMISSION_TEMPLATES = {
    "basic": ["send_message"],
    "advanced": ["send_message", "receive_message", "manage_consumers"],
    "admin": ["send_message", "receive_message", "manage_consumers", "view_status"]
}

# 注册 Consumer 时使用模板
consumer_data = {
    "name": "my-service",
    "type": "webhook",
    "owner_name": "John Doe",
    "owner_email": "john@example.com",
    "permissions": PERMISSION_TEMPLATES["advanced"]
}
```

## 监控和调试

### 日志配置

```python
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('mcp_server.log'),
        logging.StreamHandler()
    ]
)
```

### 性能监控

- 监控 API 响应时间
- 跟踪错误率
- 监控资源使用情况

```python
import time
from functools import wraps

def monitor_performance(func):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        start_time = time.time()
        result = await func(*args, **kwargs)
        duration = time.time() - start_time

        logger.info(f"{func.__name__} executed in {duration:.2f}s")
        return result
    return wrapper
```

## 故障排除

### 常见问题

1. **MCP Server 无法启动**
   - 检查 Python 路径配置
   - 确认依赖已安装
   - 查看错误日志

2. **消息发送失败**
   - 验证 API 密钥
   - 检查机器人配置
   - 确认网络连接

3. **Consumer 注册失败**
   - 检查名称唯一性
   - 验证必填字段
   - 查看权限设置

### 调试工具

```bash
# 查看 MCP Server 日志
tail -f logs/mcp_server.log

# 测试 API 连接
curl -X POST http://localhost:8001/jsonrpc \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc": "2.0", "method": "tools/list", "id": 1}'

# 检查数据库状态
sqlite3 astra_gateway.db ".tables"
```

## 更新和维护

### 工具更新

当添加新工具时：

1. 在 `mcp_server.py` 中注册工具
2. 更新工具文档
3. 添加测试用例

```python
# 添加新工具示例
def _define_tools(self):
    return {
        "existing_tool": {...},
        "new_tool": {
            "name": "new_tool",
            "description": "新工具描述",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "param": {"type": "string"}
                },
                "required": ["param"]
            }
        }
    }
```

### 版本管理

- 遵循语义化版本号
- 维护变更日志
- 提供升级指南