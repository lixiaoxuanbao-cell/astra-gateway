---
title: Astra Gateway 用户使用手册
source: USER_GUIDE.md
type: core
status: active
version: "2.0"
created: 2024-12-01
updated: 2026-03-09
owner: astra
project: astra_gateway
supersedes: USER_GUIDE_v1.md
---

# Astra Gateway 用户使用手册

## 目录

1. [简介](#简介)
2. [快速开始](#快速开始)
3. [基本操作](#基本操作)
4. [高级功能](#高级功能)
5. [最佳实践](#最佳实践)
6. [常见问题](#常见问题)
7. [故障排除](#故障排除)

## 简介

Astra Gateway 是一个功能强大的飞书消息网关，提供了多种方式来集成和管理飞书机器人。无论您是开发者、系统管理员还是产品经理，本手册都能帮助您快速上手并充分利用网关的功能。

### 核心功能

- **消息发送**: 支持文本、卡片、文件、图片等多种消息类型
- **多机器人管理**: 统一管理多个机器人实例
- **Consumer 注册**: 安全的 API 访问控制
- **WebSocket 实时接收**: 实时处理飞书消息
- **RPA 集成**: 自动化消息注入
- **MCP 工具**: AI 友好的接口

## 快速开始

### 1. 准备工作

在使用 Astra Gateway 之前，请确保：

- 已注册飞书应用并获取 App ID 和 App Secret
- 配置了正确的机器人权限
- 准备了目标聊天 ID

### 2. 获取 API 凭证

1. 登录飞书开放平台
2. 创建应用或使用现有应用
3. 记录 App ID 和 App Secret
4. 配置机器人权限

### 3. 配置网关

编辑 `configs/bot_config.json`：

```json
{
  "bots": {
    "astra": {
      "env_suffix": "",
      "projects": ["claude_code"],
      "chat_id": "oc_your_chat_id"
    },
    "ops": {
      "env_suffix": "OPS",
      "projects": ["default"],
      "chat_id": "oc_another_chat_id"
    }
  },
  "default_bot": "astra"
}
```

### 4. 启动服务

```bash
# 启动所有服务
./start_all.sh

# 或分别启动
python -m src.api.main          # API 服务
python -m src.mcp              # MCP 服务
python scripts/start_websocket_receiver.py  # WebSocket 接收
python scripts/start_rpa_injector.py       # RPA 注入
```

### 5. 验证安装

```bash
# 检查 API 服务
curl http://localhost:8000/health

# 测试消息发送
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "text",
    "content": "测试消息"
  }'
```

## 基本操作

### 1. 注册 Consumer

每个需要使用 API 的服务都需要注册为 Consumer。

#### 使用 API 注册

```bash
curl -X POST http://localhost:8000/api/v1/consumers \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "name": "my-service",
    "type": "webhook",
    "owner_name": "John Doe",
    "owner_email": "john@example.com",
    "description": "我的服务",
    "allowed_bots": ["astra", "ops"],
    "permissions": ["send_message"],
    "rate_limit": 60
  }'
```

#### 使用 MCP 工具注册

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
      "allowed_bots": ["astra"],
      "permissions": ["send_message"]
    }
  }
}
```

#### 注册成功后，您将获得：

- API Key: 用于身份验证
- API Secret: 用于请求签名
- Consumer ID: 内部标识

### 2. 发送消息

#### 发送文本消息

```bash
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "text",
    "content": "你好，这是一条测试消息",
    "chat_id": "oc_your_chat_id"
  }'
```

#### 发送卡片消息

```bash
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "card",
    "content": {
      "title": "系统通知",
      "content": "系统将于今晚进行维护升级"
    },
    "chat_id": "oc_your_chat_id"
  }'
```

#### 发送文件

```bash
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "file",
    "content": "/path/to/your/document.pdf",
    "chat_id": "oc_your_chat_id"
  }'
```

#### 回复消息

```bash
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "text",
    "content": "收到！我马上处理",
    "parent_id": "om_xxx",
    "thread_id": "om_yyy",
    "chat_id": "oc_your_chat_id"
  }'
```

### 3. 查看消息历史

```bash
# 获取所有消息
curl "http://localhost:8000/api/v1/messages?limit=10&offset=0" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"

# 按机器人筛选
curl "http://localhost:8000/api/v1/messages?bot_id=astra&limit=5" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"

# 按日期筛选
curl "http://localhost:8000/api/v1/messages?start_date=2026-03-01&end_date=2026-03-09" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"
```

### 4. 管理 Consumer

#### 列出所有 Consumer

```bash
curl -X GET http://localhost:8000/api/v1/consumers \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"
```

#### 查看特定 Consumer

```bash
curl -X GET http://localhost:8000/api/v1/consumers/1 \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"
```

#### 更新 Consumer

```bash
curl -X PUT http://localhost:8000/api/v1/consumers/1 \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "description": "更新后的描述",
    "permissions": ["send_message", "receive_message"],
    "rate_limit": 100
  }'
```

#### 删除 Consumer

```bash
curl -X DELETE http://localhost:8000/api/v1/consumers/1 \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"
```

#### 重新生成 API 密钥

```bash
curl -X POST http://localhost:8000/api/v1/consumers/1/regenerate-keys \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"
```

## 高级功能

### 1. 批量操作

#### 批量发送消息

```bash
curl -X POST http://localhost:8000/api/v1/messages/batch \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "messages": [
      {
        "bot_id": "astra",
        "type": "text",
        "content": "消息1",
        "chat_id": "oc_xxx"
      },
      {
        "bot_id": "ops",
        "type": "card",
        "content": {
          "title": "消息2",
          "content": "卡片内容"
        },
        "chat_id": "oc_yyy"
      }
    ]
  }'
```

#### 批量注册 Consumer

```python
import requests
import json

# 配置
BASE_URL = "http://localhost:8000/api/v1"
HEADERS = {
    "Content-Type": "application/json",
    "Authorization": "Bearer your_api_key",
    "X-API-Secret": "your_api_secret"
}

# 批量注册数据
batch_data = [
    {
        "name": "service1",
        "type": "webhook",
        "owner_name": "User 1",
        "owner_email": "user1@example.com",
        "allowed_bots": ["astra"]
    },
    {
        "name": "service2",
        "type": "webhook",
        "owner_name": "User 2",
        "owner_email": "user2@example.com",
        "allowed_bots": ["ops"]
    }
]

# 发送请求
response = requests.post(
    f"{BASE_URL}/consumers/batch",
    json={"consumers": batch_data},
    headers=HEADERS
)
print(response.json())
```

### 2. 定时任务

使用 cron 设置定时消息发送：

```bash
# 编辑 crontab
crontab -e

# 添加定时任务（每天早上9点发送提醒）
0 9 * * * curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret" \
  -d '{
    "bot_id": "astra",
    "type": "text",
    "content": "早上好！记得查看今天的任务",
    "chat_id": "oc_your_chat_id"
  }'
```

### 3. Webhook 接收

创建一个简单的 webhook 接收服务：

```python
from flask import Flask, request, jsonify
import requests

app = Flask(__name__)

@app.route('/webhook', methods=['POST'])
def webhook():
    data = request.json

    # 处理消息
    if data.get('type') == 'message':
        # 回复消息
        reply_data = {
            "bot_id": "astra",
            "type": "text",
            "content": f"收到消息: {data['content']}",
            "chat_id": data['chat_id']
        }

        requests.post(
            "http://localhost:8000/api/v1/messages",
            json=reply_data,
            headers={
                "Authorization": "Bearer your_api_key",
                "X-API-Secret": "your_api_secret",
                "Content-Type": "application/json"
            }
        )

    return jsonify({"success": True})

if __name__ == '__main__':
    app.run(port=5000)
```

### 4. 错误处理

#### 重试机制

```python
import requests
import time
from requests.exceptions import RequestException

def send_with_retry(message, max_retries=3, delay=2):
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer your_api_key",
        "X-API-Secret": "your_api_secret"
    }

    for attempt in range(max_retries):
        try:
            response = requests.post(
                "http://localhost:8000/api/v1/messages",
                json=message,
                headers=headers
            )
            response.raise_for_status()
            return response.json()
        except RequestException as e:
            if attempt == max_retries - 1:
                raise
            time.sleep(delay * (attempt + 1))
```

#### 日志记录

```python
import logging
from datetime import datetime

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def send_and_log(message):
    try:
        result = requests.post(
            "http://localhost:8000/api/v1/messages",
            json=message,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer your_api_key",
                "X-API-Secret": "your_api_secret"
            }
        )

        logger.info(f"消息发送成功: {message}, 结果: {result.json()}")
        return result.json()

    except Exception as e:
        logger.error(f"消息发送失败: {message}, 错误: {str(e)}")
        raise
```

## 最佳实践

### 1. API 密钥管理

- 使用环境变量存储 API 密钥
- 不要在代码中硬编码密钥
- 定期轮换 API 密钥

```bash
# 设置环境变量
export FEISHU_API_KEY="your_api_key"
export FEISHU_API_SECRET="your_api_secret"

# 在代码中使用
import os
api_key = os.getenv('FEISHU_API_KEY')
api_secret = os.getenv('FEISHU_API_SECRET')
```

### 2. 消息发送优化

- 使用批量 API 减少请求次数
- 为重要消息添加重试逻辑
- 处理异步响应

```python
# 批量发送示例
def send_daily_reports():
    messages = []

    # 构建消息列表
    for chat_id in ["oc_xxx", "oc_yyy", "oc_zzz"]:
        messages.append({
            "bot_id": "astra",
            "type": "text",
            "content": "日报已生成",
            "chat_id": chat_id
        })

    # 批量发送
    response = requests.post(
        "http://localhost:8000/api/v1/messages/batch",
        json={"messages": messages},
        headers=headers
    )

    return response.json()
```

### 3. 权限控制

- 遵循最小权限原则
- 定期审核权限设置
- 使用 Consumer 级别的权限控制

```python
# 权限检查
def check_permission(consumer_id, required_permission):
    # 获取 Consumer 信息
    response = requests.get(
        f"http://localhost:8000/api/v1/consumers/{consumer_id}",
        headers=headers
    )

    consumer = response.json()['data']
    return required_permission in consumer['permissions']
```

### 4. 性能监控

- 监控 API 响应时间
- 跟踪错误率
- 监控资源使用情况

```python
# 简单的性能监控
import time
from functools import wraps

def monitor_performance(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        start_time = time.time()
        result = func(*args, **kwargs)
        duration = time.time() - start_time

        logger.info(f"{func.__name__} 耗时: {duration:.2f}s")
        return result
    return wrapper

@monitor_performance
def send_message(message):
    # 发送消息逻辑
    pass
```

## 常见问题

### Q: 消息发送失败怎么办？

A: 请按以下步骤排查：

1. 检查 API 密钥是否正确
2. 验证机器人配置是否正确
3. 检查网络连接
4. 查看错误日志

```bash
# 检查日志
tail -f logs/astra_gateway.log

# 检查机器人状态
curl http://localhost:8000/api/v1/bots/astra/status
```

### Q: 如何处理消息重试？

A: 系统内置了重试机制，您也可以自行实现：

```python
def send_with_retry(message, max_retries=3):
    for attempt in range(max_retries):
        try:
            response = requests.post(
                "http://localhost:8000/api/v1/messages",
                json=message,
                headers=headers
            )
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            time.sleep(5)  # 等待 5 秒后重试
```

### Q: 如何限制消息发送频率？

A: 通过 Consumer 的 `rate_limit` 参数设置：

```json
{
  "name": "my-service",
  "type": "webhook",
  "rate_limit": 60,  // 每分钟最多 60 条消息
  "permissions": ["send_message"]
}
```

### Q: 如何接收飞书消息？

A: 需要配置 webhook 接收地址：

1. 在飞书开放平台配置 webhook URL
2. 创建接收服务
3. 处理飞书事件

```python
@app.route('/feishu/webhook', methods=['POST'])
def handle_feishu_webhook():
    data = request.json

    # 验证签名
    if not verify_signature(request):
        return jsonify({"code": 1, "msg": "签名验证失败"})

    # 处理消息事件
    if data.get('type') == 'im.message.receive_v1':
        # 处理接收到的消息
        process_message(data['event'])

    return jsonify({"code": 0, "msg": "success"})
```

### Q: 如何查看消息发送状态？

A: 使用消息 ID 查询：

```bash
curl "http://localhost:8000/api/v1/messages/om_xxx" \
  -H "Authorization: Bearer your_api_key" \
  -H "X-API-Secret: your_api_secret"
```

## 故障排除

### 1. 网关无法启动

```bash
# 检查端口占用
netstat -tulpn | grep :8000

# 检查配置文件
python -c "import json; json.load(open('configs/bot_config.json'))"

# 检查环境变量
echo $FEISHU_APP_ID
echo $FEISHU_APP_SECRET
```

### 2. 消息发送失败

```bash
# 检查 API 密钥
curl -X POST http://localhost:8000/api/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer invalid_key" \
  -d '{"bot_id": "astra", "type": "text", "content": "test"}'

# 查看详细错误
tail -f logs/astra_gateway.log | grep -i error
```

### 3. WebSocket 连接问题

```bash
# 检查 WebSocket 服务状态
ps aux | grep websocket_receiver

# 查看日志
tail -f logs/websocket_receiver.log

# 测试 WebSocket 连接
curl -i -N -H "Connection: Upgrade" \
  -H "Upgrade: websocket" \
  -H "Host: localhost:8000" \
  -H "Origin: http://localhost:8000" \
  http://localhost:8000/ws
```

### 4. RPA 注入失败

```bash
# 检查 RPA 进程
ps aux | grep rpa_injector

# 查看日志
tail -f logs/rpa_injector.log

# 测试消息注入
echo "test message" | python scripts/test_rpa_injector.py
```

### 5. 数据库问题

```bash
# 检查数据库文件
ls -la astra_gateway.db

# 验证数据库完整性
sqlite3 astra_gateway.db "PRAGMA integrity_check;"

# 查看表结构
sqlite3 astra_gateway_db ".schema"
```

### 6. 获取帮助

如果问题无法解决：

1. 查看文档：`docs/` 目录
2. 搜索日志：`logs/` 目录
3. 提交 Issue：在 GitHub 上创建问题
4. 联系支持：support@example.com

```bash
# 生成系统报告
./scripts/generate_system_report.sh
```

## 联系信息

- 技术支持：support@example.com
- 文档：https://docs.astra-gateway.com
- 问题反馈：https://github.com/your-org/astra_gateway/issues
- 社区：https://discord.gg/astra-gateway