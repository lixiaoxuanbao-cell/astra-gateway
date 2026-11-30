---
title: 统一捕获功能灰度发布计划
source: docs/ops/rollout_plan_unified_capture_20260427.md
type: ops
status: active
version: "1.0"
created: 2026-04-27
updated: 2026-04-27
owner: astra
project: astra_gateway
supersedes: rollout_plan_unified_capture_20260330.md
---

# 统一捕获功能灰度发布计划

> **版本**: 3.3.2 → 3.4.0
> **发布日期**: 2026-04-27
> **功能**: Session捕获统一化（RPA + CLI双模式支持）

## 1. 变更概述

### 1.1 核心变更
- **统一捕获机制**: `BaseRPACaptureTask` 同时支持 RPA 和 CLI 模式
- **心跳检测优化**: 五级检测逻辑（L1-L5），更准确的会话状态判断
- **任务调度改进**: `SessionCaptureQueue` 支持多 session 并发捕获
- **超时保护**: 强制超时机制防止僵尸会话

### 1.2 影响范围
- 影响模块: `src/processors/`, `src/services/session_capture_queue/`
- 数据库变更: 无（使用现有 `gateway_sessions` 表）
- API变更: 无（内部重构）
- 配置变更: 新增 `heartbeat_timeout`, `force_timeout` 配置项

## 2. 数据库备份步骤

### 2.1 备份前检查
```bash
# 检查数据库连接
psql -U postgres -d astra_gateway -c "SELECT 1;"

# 检查当前会话数量
psql -U postgres -d astra_gateway -c "SELECT COUNT(*) FROM gateway_sessions;"
```

### 2.2 执行备份
```bash
# 创建备份目录
mkdir -p /backups/astra_gateway/20260427

# 全量备份
pg_dump -U postgres -d astra_gateway \
  -F c -f /backups/astra_gateway/20260427/pre_release_20260427.dump

# 验证备份文件
pg_restore -l /backups/astra_gateway/20260427/pre_release_20260427.dump | head -20
```

### 2.3 关键表备份
```bash
# 备份 gateway_sessions 表（核心）
pg_dump -U postgres -d astra_gateway \
  -t gateway_sessions \
  -f /backups/astra_gateway/20260427/gateway_sessions_20260427.sql

# 备份 received_messages 表（消息记录）
pg_dump -U postgres -d astra_gateway \
  -t received_messages \
  -f /backups/astra_gateway/20260427/received_messages_20260427.sql
```

## 3. 迁移执行步骤

### 3.1 代码部署
```bash
# 停止所有服务
scripts/start_all.sh stop

# 拉取最新代码
git pull origin main

# 检查版本
cat VERSION  # 应显示 3.4.0

# 安装依赖（如有新增）
source venv/bin/activate
pip install -r requirements.txt
```

### 3.2 配置更新
```bash
# 备份现有配置
cp .env .env.backup_20260427

# 更新配置（如有新增）
# vim .env
```

### 3.3 数据库迁移（如有）
```bash
# 检查待执行的迁移
alembic current

# 执行迁移（如有）
alembic upgrade head

# 验证迁移结果
alembic history
```

### 3.4 服务启动
```bash
# 启动所有服务
scripts/start_all.sh start

# 检查服务状态
scripts/start_all.sh status

# 查看启动日志
tail -f logs/gateway_api.log
tail -f logs/websocket.log
tail -f logs/claude_rpa.log
```

## 4. 灰度发布计划

### 4.1 灰度策略
- **阶段1**: 10% 流量（1小时观察期）
- **阶段2**: 50% 流量（4小时观察期）
- **阶段3**: 100% 流量（24小时观察期）

### 4.2 阶段1: 10% 灰度（2026-04-27 18:00-19:00）

**目标用户**: 测试环境 + 内部用户

**开启方式**:
```bash
# 环境变量控制（推荐）
export CAPTURE_MODE_UNIFIED=true
export CAPTURE_GRAY_RATIO=0.1

# 或配置文件控制
# vim configs/capture_config.json
{
  "unified_capture_enabled": true,
  "gray_ratio": 0.1,
  "whitelist_users": ["test_user_1", "test_user_2"]
}
```

**验证项**:
- [ ] RPA 模式消息捕获正常
- [ ] CLI 模式消息捕获正常
- [ ] 心跳检测触发准确
- [ ] 超时保护机制生效
- [ ] 无 Python 异常日志
- [ ] 会话状态正确更新

**回滚条件**:
- 错误率 > 5%
- 捕获失败率 > 10%
- 出现数据库死锁
- 出现内存泄漏

### 4.3 阶段2: 50% 灰度（2026-04-27 19:00-23:00）

**开启方式**:
```bash
export CAPTURE_GRAY_RATIO=0.5
# 或修改配置文件
```

**验证项**:
- [ ] 性能指标无下降
- [ ] 并发处理正常
- [ ] 数据库连接池稳定
- [ ] 日志量正常增长
- [ ] 用户反馈无异常

**回滚条件**:
- 响应时间增加 > 50%
- 数据库连接数 > 80%
- CPU 使用率 > 90%
- 内存使用率 > 85%

### 4.4 阶段3: 100% 全量（2026-04-28 00:00+）

**开启方式**:
```bash
export CAPTURE_GRAY_RATIO=1.0
# 或完全移除灰度限制
```

**验证项**:
- [ ] 所有功能正常运行
- [ ] 监控指标稳定
- [ ] 用户反馈良好
- [ ] 无新出现的问题

## 5. 监控指标和阈值

### 5.1 关键指标

| 指标 | 正常阈值 | 警告阈值 | 严重阈值 |
|------|---------|---------|---------|
| 捕获成功率 | > 99% | 95-99% | < 95% |
| 会话超时率 | < 1% | 1-5% | > 5% |
| 心跳检测准确率 | > 98% | 95-98% | < 95% |
| API 响应时间 | < 200ms | 200-500ms | > 500ms |
| 数据库连接数 | < 50% | 50-80% | > 80% |
| CPU 使用率 | < 60% | 60-90% | > 90% |
| 内存使用率 | < 70% | 70-85% | > 85% |

### 5.2 监控命令

**实时监控**:
```bash
# 服务状态监控
watch -n 10 'scripts/start_all.sh status'

# 日志监控
tail -f logs/gateway_api.log | grep -E "(ERROR|WARNING)"
tail -f logs/claude_rpa.log | grep -E "(ERROR|WARNING)"

# 数据库连接监控
psql -U postgres -d astra_gateway -c "
SELECT count(*) as active_connections
FROM pg_stat_activity
WHERE state = 'active';
"

# 会话捕获监控
psql -U postgres -d astra_gateway -c "
SELECT
  COUNT(*) as total_sessions,
  COUNT(CASE WHEN status = 'capturing' THEN 1 END) as capturing,
  COUNT(CASE WHEN status = 'completed' THEN 1 END) as completed,
  COUNT(CASE WHEN status = 'failed' THEN 1 END) as failed
FROM gateway_sessions
WHERE created_at > NOW() - INTERVAL '1 hour';
"
```

**性能监控**:
```bash
# CPU 和内存
top -p $(pgrep -f "uvicorn|python.*rpa")

# 进程资源使用
ps aux | grep -E "(uvicorn|rpa)" | awk '{print $3, $4, $11}'
```

### 5.3 告警配置

```yaml
# 示例告警规则
alerts:
  - name: capture_failure_rate
    condition: failure_rate > 10%
    duration: 5m
    severity: critical
    action: rollback

  - name: session_timeout_rate
    condition: timeout_rate > 5%
    duration: 10m
    severity: warning
    action: investigate

  - name: database_connection_high
    condition: db_connections > 80%
    duration: 5m
    severity: critical
    action: scale_or_rollback
```

## 6. 回滚方案

### 6.1 回滚触发条件
- 捕获失败率 > 10%
- 系统响应时间增加 > 100%
- 数据库性能严重下降
- 出现数据一致性问题
- 用户强烈投诉

### 6.2 快速回滚步骤

**步骤1: 立即停止灰度**
```bash
# 关闭统一捕获功能
export CAPTURE_MODE_UNIFIED=false
# 或设置灰度比例为 0
export CAPTURE_GRAY_RATIO=0
```

**步骤2: 重启服务**
```bash
# 重启所有服务
scripts/start_all.sh restart

# 验证服务状态
scripts/start_all.sh status
```

**步骤3: 代码回滚（如需要）**
```bash
# 停止服务
scripts/start_all.sh stop

# 回滚代码
git reset --hard HEAD~1  # 回滚一个版本
# 或
git checkout tags/v3.3.2  # 回滚到稳定版本

# 重新安装依赖
source venv/bin/activate
pip install -r requirements.txt

# 启动服务
scripts/start_all.sh start
```

**步骤4: 数据库回滚（如需要）**
```bash
# 停止应用服务
scripts/start_all.sh stop

# 回滚数据库迁移
alembic downgrade -1  # 回滚一个版本

# 恢复数据库备份（如需要）
pg_restore -U postgres -d astra_gateway \
  -j 4 \
  --clean --if-exists \
  /backups/astra_gateway/20260427/pre_release_20260427.dump

# 启动服务
scripts/start_all.sh start
```

### 6.3 回滚验证
```bash
# 验证旧版本功能正常
curl -s http://localhost:8000/health | jq .

# 验证数据库连接正常
psql -U postgres -d astra_gateway -c "SELECT NOW();"

# 验证日志无错误
tail -100 logs/gateway_api.log | grep -i error || echo "No errors"
```

## 7. 风险评估

### 7.1 技术风险

| 风险 | 可能性 | 影响 | 缓解措施 |
|------|-------|------|---------|
| 捕获逻辑Bug | 中 | 高 | 充分测试，灰度发布 |
| 性能下降 | 低 | 中 | 性能测试，监控指标 |
| 数据库连接耗尽 | 低 | 高 | 连接池配置，限流 |
| 内存泄漏 | 低 | 高 | 长时间运行测试 |
| 会话状态不一致 | 中 | 中 | 事务隔离，幂等设计 |

### 7.2 业务风险

| 风险 | 可能性 | 影响 | 缓解措施 |
|------|-------|------|---------|
| 用户体验下降 | 低 | 中 | 灰度发布，用户反馈 |
| 消息丢失 | 极低 | 高 | 消息持久化，重试机制 |
| 会话无法恢复 | 低 | 高 | 会话状态备份 |
| 功能回退 | 极低 | 中 | 保留旧版本代码 |

## 8. 应急联系人

| 角色 | 姓名 | 联系方式 | 负责范围 |
|------|------|---------|---------|
| 发布负责人 | astra | 飞书 | 发布决策，回滚授权 |
| 开发负责人 | - | 飞书 | 技术问题，Bug修复 |
| 运维负责人 | - | 飞书 | 基础设施，资源保障 |
| 测试负责人 | - | 飞书 | 测试验证，质量把关 |

## 9. 发布后检查清单

### 9.1 功能验证
- [ ] RPA 模式消息捕获正常
- [ ] CLI 模式消息捕获正常
- [ ] 心跳检测准确无误
- [ ] 超时保护机制生效
- [ ] 会话状态正确更新
- [ ] 消息发送功能正常

### 9.2 性能验证
- [ ] API 响应时间正常
- [ ] 数据库查询性能正常
- [ ] 内存使用稳定
- [ ] CPU 使用正常
- [ ] 并发处理能力达标

### 9.3 监控验证
- [ ] 所有监控指标正常
- [ ] 告警规则已配置
- [ ] 日志收集正常
- [ ] 错误日志无异常

### 9.4 文档更新
- [ ] 更新操作手册
- [ ] 更新故障排查手册
- [ ] 更新 API 文档
- [ ] 更新架构文档

## 10. 附录

### 10.1 相关文档
- [技术方案](../design/unified_capture_design_20260420.md)
- [测试报告](../reports/unified_capture_test_report_20260425.md)
- [架构审计](../reports/architecture_audit_20260329.md)

### 10.2 变更日志
- 3.4.0 (2026-04-27): 统一捕获功能首次发布
- 3.3.2 (2026-04-20): 优化心跳检测逻辑
- 3.3.1 (2026-04-15): 修复会话状态不一致问题

---

**审批记录**:

| 审批人 | 角色 | 状态 | 时间 |
|-------|------|------|------|
| - | 开发负责人 | 待审批 | - |
| - | 测试负责人 | 待审批 | - |
| - | 运维负责人 | 待审批 | - |
| astra | 发布负责人 | 待审批 | - |