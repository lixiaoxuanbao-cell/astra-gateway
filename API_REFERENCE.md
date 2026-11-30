---
title: Astra Gateway API 参考文档
source: API_REFERENCE.md
type: api
status: active
version: "2.0"
created: 2024-12-01
updated: 2026-03-09
owner: astra
project: astra_gateway
supersedes: API_REFERENCE_v1.md
---

# Astra Gateway API 参考文档

## 目录

1. [概览](#概览)
2. [认证](#认证)
3. [消息 API](#消息-api)
4. [Consumer API](#consumer-api)
5. [Bot API](#bot-api)
6. [网关管理 API](#网关管理-api)
7. [错误响应](#错误响应)
8. [代码示例](#代码示例)

## 概览

Astra Gateway 提供 REST API 接口，支持以下功能：

- 消息发送（文本、卡片、文件、图片）
- Consumer 管理
- Bot 管理
- 网关状态查询
- WebSocket 接收服务

### 基础信息

- **Base URL**: `http://localhost:8000`
- **API 版本**: v1
- **Content-Type**: `application/json`
- **响应格式**: JSON

## 认证

### API Key 认证

```http
Authorization: Bearer your_api_key
X-API-Secret: your_api_secret
```

### 管理员认证

```http
X-Admin-Token: your_admin_token
```

## 消息 API

### 发送消息

#### POST /api/v1/messages

发送各种类型的消息到飞书。

**请求参数**：

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| bot_id | string | 是 | 机器人 ID |
| type | string | 是 | 消息类型：text, card, file, image |
| content | object/string | 是 | 消息内容 |
| chat_id | string | 否 | 目标聊天 ID |
| open_id | string | 否 | 目标用户 Open ID |
| thread_id | string | 否 | 根消息 ID（用于回复） |
| parent_id | string | 否 | 父消息 ID（用于回复） |

**文本消息示例**：

```json
{
  "bot_id": "astra",
  "type": "text",
  "content": "这是一条测试消息",
  "chat_id": "oc_xxx"
}
```

**卡片消息示例**：

```json
{
  "bot_id": "astra",
  "type": "card",
  "content": {
    "title": "通知",
    "content": "这是一个重要通知"
  },
  "chat_id": "oc_xxx"
}
```

**文件消息示例**：

```json
{
  "bot_id": "astra",
  "type": "file",
  "content": "/path/to/document.pdf",
  "chat_id": "oc_xxx"
}
```

**响应**：

```json
{
  "success": true,
  "data": {
    "message_id": "om_xxx",
    "bot_id": "astra",
    "status": "sent",
    "timestamp": "2026-03-09T10:00:00Z"
  }
}
```

### 批量发送消息

#### POST /api/v1/messages/batch

批量发送多条消息。

**请求参数**：

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| messages | array | 是 | 消息列表 |

**示例**：

```json
{
  "messages": [
    {
      "bot_id": "astra",
      "type": "text",
      "content": "消息 1",
      "chat_id": "oc_xxx"
    },
    {
      "bot_id": "ops",
      "type": "card",
      "content": {
        "title": "消息 2",
        "content": "卡片内容"
      },
      "chat_id": "oc_yyy"
    }
  ]
}
```

### 获取消息状态

#### GET /api/v1/messages/{message_id}

查询消息发送状态。

**响应**：

```json
{
  "success": true,
  "data": {
    "message_id": "om_xxx",
    "bot_id": "astra",
    "status": "delivered",
    "delivered_at": "2026-03-09T10:01:00Z",
    "error": null
  }
}
```

### 获取消息历史

#### GET /api/v1/messages

获取消息发送历史。

**查询参数**：

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| bot_id | string | 否 | 机器人 ID |
| chat_id | string | 否 | 聊天 ID |
| status | string | 否 | 消息状态 |
| start_date | string | 否 | 开始日期 (YYYY-MM-DD) |
| end_date | string | 否 | 结束日期 (YYYY-MM-DD) |
| limit | integer | 否 | 返回数量限制（默认 100） |
| offset | integer | 否 | 偏移量 |

**响应**：

```json
{
  "success": true,
  "data": {
    "messages": [
      {
        "id": 1,
        "message_id": "om_xxx",
        "bot_id": "astra",
        "type": "text",
        "content": "消息内容",
        "chat_id": "oc_xxx",
        "status": "delivered",
        "created_at": "2026-03-09T10:00:00Z"
      }
    ],
    "total": 100,
    "limit": 100,
    "offset": 0
  }
}
```

## Consumer API

### 注册 Consumer

#### POST /api/v1/consumers

注册新的消费者。

**请求参数**：

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| name | string | 是 | 消费者名称（唯一） |
| type | string | 是 | 消费者类型：webhook, skill_radar, feed_bot_a |
| owner_name | string | 是 | 所有者姓名 |
| owner_email | string | 是 | 所有者邮箱 |
| description | string | 否 | 描述 |
| webhook_url | string | 否 | Webhook URL（仅 webhook 类型） |
| allowed_bots | array | 否 | 允许使用的机器人列表 |
| permissions | array | 否 | 权限列表 |
| rate_limit | integer | 否 | 速率限制（消息数/分钟） |

**示例**：

```json
{
  "name": "my-service",
  "type": "webhook",
  "owner_name": "John Doe",
  "owner_email": "john@example.com",
  "description": "我的服务",
  "webhook_url": "https://my-service.com/webhook",
  "allowed_bots": ["astra", "ops"],
  "permissions": ["send_message", "receive_message"],
  "rate_limit": 60
}
```

**响应**：

```json
{
  "success": true,
  "data": {
    "id": 1,
    "name": "my-service",
    "api_key": "sk_xxx",
    "api_secret": "sk_xxx",
    "created_at": "2026-03-09T10:00:00Z"
  }
}
```

### 获取 Consumer 列表

#### GET /api/v1/consumers

获取所有消费者列表。

**查询参数**：

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| skip | integer | 否 | 跳过数量（默认 0） |
| limit | integer | 否 | 返回数量限制（默认 100） |
| status | string | 否 | 状态：active, inactive |

**响应**：

```json
{
  "success": true,
  "data": {
    "consumers": [
      {
        "id": 1,
        "name": "my-service",
        "type": "webhook",
        "status": "active",
        "owner_name": "John Doe",
        "created_at": "2026-03-09T10:00:00Z"
      }
    ],
    "total": 1,
    "limit": 100,
    "skip": 0
  }
}
```

### 获取 Consumer 详情

#### GET /api/v1/consumers/{consumer_id}

获取特定消费者的详细信息。

**响应**：

```json
{
  "success": true,
  "data": {
    "id": 1,
    "name": "my-service",
    "type": "webhook",
    "status": "active",
    "owner_name": "John Doe",
    "owner_email": "john@example.com",
    "description": "我的服务",
    "webhook_url": "https://my-service.com/webhook",
    "allowed_bots": ["astra", "ops"],
    "permissions": ["send_message", "receive_message"],
    "rate_limit": 60,
    "created_at": "2026-03-09T10:00:00Z",
    "updated_at": "2026-03-09T10:00:00Z"
  }
}
```

### 更新 Consumer

#### PUT /api/v1/consumers/{consumer_id}

更新消费者信息。

**请求参数**：（与注册相同，除了 name）

**响应**：

```json
{
  "success": true,
  "data": {
    "id": 1,
    "name": "my-service",
    "updated_at": "2026-03-09T11:00:00Z"
  }
}
```

### 删除 Consumer

#### DELETE /api/v1/consumers/{consumer_id}

删除消费者。

**响应**：

```json
{
  "success": true,
  "data": {
    "message": "Consumer deleted successfully"
  }
}
```

### 生成新的 API 密钥

#### POST /api/v1/consumers/{consumer_id}/regenerate-keys

为消费者生成新的 API 密钥。

**响应**：

```json
{
  "success": true,
  "data": {
    "api_key": "sk_xxx",
    "api_secret": "sk_xxx"
  }
}
```

## Bot API

### 获取 Bot 列表

#### GET /api/v1/bots

获取所有配置的机器人列表。

**响应**：

```json
{
  "success": true,
  "data": {
    "bots": [
      {
        "id": "astra",
        "name": "Astra",
        "status": "connected",
        "chat_count": 5,
        "last_active": "2026-03-09T10:00:00Z"
      }
    ]
  }
}
```

### 获取 Bot 详情

#### GET /api/v1/bots/{bot_id}

获取特定机器人的详细信息。

**响应**：

```json
{
  "success": true,
  "data": {
    "id": "astra",
    "name": "Astra",
    "status": "connected",
    "config": {
      "env_suffix": "",
      "projects": ["claude_code"],
      "chat_id": "oc_xxx"
    },
    "stats": {
      "messages_sent": 1000,
      "errors": 5,
      "last_message": "2026-03-09T10:00:00Z"
    }
  }
```

### 检查 Bot 连接状态

#### GET /api/v1/bots/{bot_id}/status

检查机器人的连接状态。

**响应**：

```json
{
  "success": true,
  "data": {
    "bot_id": "astra",
    "status": "connected",
    "last_heartbeat": "2026-03-09T10:00:00Z",
    "latency": 120
  }
}
```

## 网关管理 API

### 获取网关状态

#### GET /api/v1/gateway/status

获取网关整体状态（需要管理员权限）。

**响应**：

```json
{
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
    "notifications": {
      "pending": 5
    },
    "bots": {
      "astra": "connected",
      "ops": "connected"
    },
    "timestamp": "2026-03-09T10:00:00Z"
  }
}
```

### 获取系统统计

#### GET /api/v1/gateway/stats

获取系统统计数据。

**响应**：

```json
{
  "success": true,
  "data": {
    "hourly_stats": [
      {
        "hour": "2026-03-09T10:00:00Z",
        "messages_sent": 100,
        "errors": 2
      }
    ],
    "daily_stats": [
      {
        "date": "2026-03-09",
        "messages_sent": 1000,
        "errors": 20
      }
    ]
  }
}
```

### 清理待处理消息

#### POST /api/v1/gateway/cleanup

清理待处理的消息（需要管理员权限）。

**请求参数**：

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| days | integer | 否 | 清理多少天前的消息 |

**响应**：

```json
{
  "success": true,
  "data": {
    "cleaned_messages": 100,
    "cleaned_notifications": 5
  }
}
```

## 错误响应

所有错误响应都遵循以下格式：

```json
{
  "success": false,
  "error": {
    "code": "ERROR_CODE",
    "message": "错误描述",
    "details": "详细信息（可选）"
  }
}
```

### 错误代码

| 代码 | 描述 |
|------|------|
| AUTH_REQUIRED | 需要认证 |
| INVALID_API_KEY | 无效的 API 密钥 |
| INSUFFICIENT_PERMISSION | 权限不足 |
| RESOURCE_NOT_FOUND | 资源未找到 |
| VALIDATION_ERROR | 验证错误 |
| RATE_LIMIT_EXCEEDED | 超出速率限制 |
| INTERNAL_ERROR | 内部错误 |
| BOT_NOT_AVAILABLE | 机器人不可用 |
| MESSAGE_DELIVERY_FAILED | 消息发送失败 |

## 代码示例

### Python 示例

```python
import requests
import json

# 配置
BASE_URL = "http://localhost:8000/api/v1"
API_KEY = "your_api_key"
API_SECRET = "your_api_secret"

headers = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {API_KEY}",
    "X-API-Secret": API_SECRET
}

# 发送文本消息
def send_text_message(bot_id, content, chat_id=None):
    url = f"{BASE_URL}/messages"
    data = {
        "bot_id": bot_id,
        "type": "text",
        "content": content
    }
    if chat_id:
        data["chat_id"] = chat_id

    response = requests.post(url, json=data, headers=headers)
    return response.json()

# 注册 Consumer
def register_consumer(name, type, owner_name, owner_email, **kwargs):
    url = f"{BASE_URL}/consumers"
    data = {
        "name": name,
        "type": type,
        "owner_name": owner_name,
        "owner_email": owner_email,
        **kwargs
    }

    response = requests.post(url, json=data, headers=headers)
    return response.json()

# 使用示例
if __name__ == "__main__":
    # 发送消息
    result = send_text_message("astra", "Hello from API!", "oc_xxx")
    print("发送结果:", result)

    # 注册 Consumer
    consumer = register_consumer(
        name="my-service",
        type="webhook",
        owner_name="John Doe",
        owner_email="john@example.com",
        allowed_bots=["astra"],
        permissions=["send_message"]
    )
    print("Consumer:", consumer)
```

### JavaScript 示例

```javascript
const baseUrl = 'http://localhost:8000/api/v1';
const apiKey = 'your_api_key';
const apiSecret = 'your_api_secret';

const headers = {
    'Content-Type': 'application/json',
    'Authorization': `Bearer ${apiKey}`,
    'X-API-Secret': apiSecret
};

// 发送消息
async function sendMessage(botId, type, content, chatId = null) {
    const url = `${baseUrl}/messages`;
    const body = {
        bot_id: botId,
        type,
        content
    };

    if (chatId) {
        body.chat_id = chatId;
    }

    const response = await fetch(url, {
        method: 'POST',
        headers,
        body: JSON.stringify(body)
    });

    return response.json();
}

// 注册 Consumer
async function registerConsumer(data) {
    const url = `${baseUrl}/consumers`;

    const response = await fetch(url, {
        method: 'POST',
        headers,
        body: JSON.stringify(data)
    });

    return response.json();
}

// 使用示例
(async () => {
    // 发送消息
    const messageResult = await sendMessage(
        'astra',
        'text',
        'Hello from JavaScript!',
        'oc_xxx'
    );
    console.log('发送结果:', messageResult);

    // 注册 Consumer
    const consumerData = {
        name: 'my-service',
        type: 'webhook',
        owner_name: 'John Doe',
        owner_email: 'john@example.com',
        allowed_bots: ['astra'],
        permissions: ['send_message']
    };

    const consumer = await registerConsumer(consumerData);
    console.log('Consumer:', consumer);
})();
```

### cURL 示例

```bash
# 发送文本消息
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "text",
    "content": "Hello from cURL!",
    "chat_id": "oc_xxx"
  }'

# 注册 Consumer
curl -X POST http://localhost:8000/api/v1/consumers \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "name": "my-service",
    "type": "webhook",
    "owner_name": "John Doe",
    "owner_email": "john@example.com",
    "allowed_bots": ["astra"],
    "permissions": ["send_message"]
  }'

# 获取网关状态
curl -X GET http://localhost:8000/api/v1/gateway/status \
  -H "X-Admin-Token: your_admin_token"
```