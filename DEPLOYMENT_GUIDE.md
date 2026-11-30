---
title: Astra Gateway 部署指南
source: DEPLOYMENT_GUIDE.md
type: ops
status: active
version: "2.0"
created: 2024-12-01
updated: 2026-03-09
owner: astra
project: astra_gateway
supersedes: DEPLOYMENT_GUIDE_v1.md
---

# Astra Gateway 部署指南

## 目录

1. [环境准备](#环境准备)
2. [本地部署](#本地部署)
3. [Docker 部署](#docker-部署)
4. [生产环境部署](#生产环境部署)
5. [系统服务配置](#系统服务配置)
6. [监控和日志](#监控和日志)
7. [备份和恢复](#备份和恢复)
8. [故障排除](#故障排除)

## 环境准备

### 系统要求

- **操作系统**: Linux (推荐 Ubuntu 20.04+) / macOS / Windows
- **Python**: 3.9+
- **内存**: 最少 512MB，推荐 2GB+
- **磁盘**: 最少 1GB 可用空间
- **网络**: 能够访问飞书 API

### 依赖软件

```bash
# Python 和包管理器
python3 --version  # 需要 3.9+
pip3 --version

# 基础工具
sudo apt update
sudo apt install -y git curl supervisor nginx  # Ubuntu
# 或
brew install git curl  # macOS
```

### Python 环境设置

```bash
# 创建虚拟环境
python3 -m venv venv
source venv/bin/activate  # Linux/macOS
# 或 venv\Scripts\activate  # Windows

# 升级 pip
pip install --upgrade pip

# 安装项目依赖
pip install -r requirements.txt
```

## 🛠️ 环境配置

### 开发环境

```bash
# 使用开发配置
docker-compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

### 生产环境

```bash
# 使用生产配置
docker-compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

## 📁 项目结构

```
feishu_gateway/
├── src/                    # Python后端源码
├── feishu_gateway_web/    # React前端源码
├── database/             # 数据库相关文件
├── nginx/               # Nginx配置
├── docker-compose.yml   # Docker编排配置
├── Dockerfile          # 应用Dockerfile
├── requirements.txt    # Python依赖
└── .env               # 环境变量配置
```

## 🔧 配置说明

### 环境变量

创建 `.env` 文件：

```env
# 数据库配置
DB_USER=gateway_user
DB_PASSWORD=your_secure_password

# Redis配置
REDIS_PASSWORD=your_redis_password

# 安全配置
JWT_SECRET_KEY=your_jwt_secret_key_at_least_32_chars
API_KEY_SECRET=your_api_key_secret_at_least_32_chars
ADMIN_TOKEN=your_admin_token_at_least_16_chars

# 应用配置
ENVIRONMENT=production
LOG_LEVEL=INFO

# 飞书配置
FEISHU_APP_ID=your_feishu_app_id
FEISHU_APP_SECRET=your_feishu_app_secret
FEISHU_BOT_ID=your_feishu_bot_id
```

### 数据库配置

数据库会自动初始化，包括：
- 创建必要的表结构
- 创建默认管理员账户
- 初始化基础数据

### Nginx配置

Nginx 提供以下功能：
- SSL/TLS 终止
- 负载均衡
- 静态文件服务
- 反向代理

## 🚀 部署步骤

### 1. 准备工作

```bash
# 1. 克隆代码
cd /opt
git clone <repository-url> feishu_gateway
cd feishu_gateway

# 2. 配置环境变量
cp .env.example .env
nano .env  # 编辑配置文件

# 3. 创建必要的目录
mkdir -p logs config database/backups
```

### 2. 启动服务

```bash
# 启动所有服务
docker-compose up -d

# 查看启动状态
docker-compose ps

# 查看日志
docker-compose logs -f feishu_gateway
```

### 3. 验证部署

```bash
# 检查服务健康状态
curl http://localhost:8000/api/v1/gateway/status

# 检查数据库连接
docker-compose exec feishu_gateway python -c "from src.core.database import get_db; print('Database connected successfully')"

# 检查前端是否正常工作
curl http://localhost:3000
```

## 🔄 更新和升级

### 应用更新

```bash
# 1. 拉取最新代码
git pull origin main

# 2. 重新构建并重启
docker-compose up -d --build

# 3. 运行数据库迁移
docker-compose exec feishu_gateway alembic upgrade head
```

### 数据库迁移

```bash
# 创建新的迁移
alembic revision --autogenerate -m "description of changes"

# 应用迁移
docker-compose exec feishu_gateway alembic upgrade head

# 回滚迁移
docker-compose exec feishu_gateway alembic downgrade -1
```

## 📊 监控和维护

### 日志查看

```bash
# 查看所有服务日志
docker-compose logs -f

# 查看特定服务日志
docker-compose logs -f feishu_gateway

# 查看数据库日志
docker-compose logs -f postgres
```

### 性能监控

```bash
# 查看容器资源使用
docker stats

# 查看特定容器详情
docker inspect feishu_gateway_app

# 进入容器调试
docker-compose exec feishu_gateway bash
```

### 备份策略

```bash
# 备份数据库
docker-compose exec postgres pg_dump -U gateway_user feishu_gateway > backup_$(date +%Y%m%d).sql

# 备份Redis
docker-compose exec redis redis-cli SAVE
cp $(docker-compose exec redis find /data -name "dump.rdb" | head -1) ./backups/redis_$(date +%Y%m%d).rdb

# 备份配置文件
cp .env ./backups/config_$(date +%Y%m%d).env
```

## 🔒 安全配置

### SSL证书配置

```bash
# 生成自签名证书（仅用于测试）
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout nginx/ssl/key.pem \
  -out nginx/ssl/cert.pem

# 生产环境请使用Let's Encrypt或其他CA证书
```

### 防火墙配置

```bash
# 只允许必要的端口
ufw allow 80/tcp    # HTTP
ufw allow 443/tcp   # HTTPS
ufw allow 22/tcp    # SSH

# 阻止其他端口
ufw enable
```

### 安全加固

1. **定期更新依赖**
   ```bash
   docker-compose pull
   docker-compose up -d --build
   ```

2. **监控异常访问**
   ```bash
   # 查看访问日志
tail -f logs/access.log | grep -E "(404|403|500)"
   ```

3. **定期轮换密钥**
   ```bash
   # 更新.env文件中的密钥
docker-compose restart feishu_gateway
   ```

## 🚨 故障排除

### 常见问题

#### 1. 数据库连接失败
```bash
# 检查数据库服务状态
docker-compose ps postgres

# 检查数据库日志
docker-compose logs postgres

# 手动连接测试
docker-compose exec postgres psql -U gateway_user -d feishu_gateway
```

#### 2. Redis连接失败
```bash
# 检查Redis服务状态
docker-compose ps redis

# 测试Redis连接
docker-compose exec redis redis-cli ping
```

#### 3. 应用启动失败
```bash
# 查看应用日志
docker-compose logs feishu_gateway

# 检查环境变量
docker-compose exec feishu_gateway env | grep -E "(DATABASE|REDIS|JWT)"

# 手动运行数据库迁移
docker-compose exec feishu_gateway alembic upgrade head
```

### 性能问题

#### 1. 内存不足
```bash
# 查看内存使用
docker stats

# 增加Docker内存限制（在docker-compose.yml中）
# feishu_gateway:
#   deploy:
#     resources:
#       limits:
#         memory: 2G
```

#### 2. 数据库性能
```bash
# 优化PostgreSQL配置（在docker-compose.yml中）
# postgres:
#   command: postgres -c shared_buffers=256MB -c effective_cache_size=1GB
```

## 📞 支持

如果遇到问题，请：

1. 查看日志文件
2. 检查环境配置
3. 确认依赖服务状态
4. 参考故障排除指南

如需进一步帮助，请联系系统管理员或查看项目文档。

---

**注意**：生产环境部署前，请务必：
- 修改所有默认密码和密钥
- 配置SSL证书
- 设置适当的防火墙规则
- 配置监控和告警
- 制定备份和恢复策略