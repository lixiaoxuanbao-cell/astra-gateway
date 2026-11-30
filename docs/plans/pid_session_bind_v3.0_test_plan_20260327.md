---
title: PID会话绑定v3.0方案测试计划
source: docs/plans/pid_session_bind_v3.0_test_plan_20260327.md
type: plan
status: active
version: "1.0"
created: 2026-03-27
updated: 2026-03-27
owner: astra
---

# PID会话绑定v3.0方案测试计划

## 概述

本测试计划用于验证从v3.1到v3.0方案的调整是否成功。

**测试目标**:
- 验证基类接口修改是否符合v3.0要求
- 验证无标题匹配降级逻辑
- 验证PID定位失败时直接新开终端
- 验证接口兼容性

## 测试阶段划分

### 阶段1：接口兼容性测试
**目标**: 验证基类接口修改对其他RPA实现的影响

**测试内容**:

1. 现有RPA实现测试
   - 确保其他RPA实现不受影响
   - 测试接口兼容性

2. BaseRPABridge测试
   - `find_target_window(session)` 签名测试
   - `_get_gateway_session()` 会话查询测试
   - `_inject_with_retry()` 方法测试

**测试文件**:
```
tests/test_base_rpa.py
```

### 阶段2：ClaudeWindowLocator测试
**目标**: 验证ClaudeWindowLocator接口调整后的功能

**测试内容**:

1. 接口签名测试
   - `find_window(session)` 方法参数类型测试
   - `select_new_session_strategy(session)` 参数类型测试
   - `_resume_session(session)` 参数类型测试

2. 流程功能测试
   - PID定位成功场景
   - PID定位失败 → 新开终端场景
   - PID定位失败 → resume场景
   - 无PID → 新会话场景

3. 标题匹配降级检查
   - 确保无标题匹配降级逻辑

**测试文件**:
```
tests/test_claude_code_locator.py
```

### 阶段3：ClaudeRPABridge测试
**目标**: 验证ClaudeRPABridge的清理与整合是否成功

**测试内容**:

1. 方法复用测试
   - 验证 `_inject_with_retry()` 使用基类方法
   - 验证 `find_target_window()` 正确传递session

2. 流程测试
   - 消息处理流程测试
   - 窗口定位流程测试
   - 注入过程测试

**测试文件**:
```
tests/test_claude_code_main.py
```

### 阶段4：集成测试
**目标**: 验证整个系统的集成功能

**测试内容**:

1. 端到端流程测试
   - 消息处理 → 会话查询 → 窗口定位 → 文本注入
   - 各种场景的流程完整性

2. 边界条件测试
   - 无会话信息场景
   - PID无效场景
   - 终端打开失败场景
   - Resume失败场景

**测试文件**:
```
tests/test_v3_0_adjustment.py
```

## 具体测试用例

### 1. 接口兼容性测试

| 测试编号 | 测试场景 | 操作 | 预期结果 |
|----------|----------|------|---------|
| TC-001 | 其他RPA实现调用无参数find_target_window() | 调用未修改的RPA实现 | 正常工作 |
| TC-002 | ClaudeRPABridge调用有参数find_target_window() | 发送消息 | 返回有效窗口信息 |
| TC-003 | 基类会话查询 | 查询不存在的会话 | 返回None，不影响流程 |

### 2. ClaudeWindowLocator测试

| 测试编号 | 测试场景 | 操作 | 预期结果 |
|----------|----------|------|---------|
| TC-101 | PID定位成功 | 有有效PID的会话 | 定位成功，method='pid' |
| TC-102 | PID无效 → 新会话 | PID无效但有session_id | 使用resume，method='resume' |
| TC-103 | PID无效 → 新会话 | PID无效且无session_id | 新开终端，method='new' |
| TC-104 | 无标题匹配降级 | 所有PID定位失败场景 | 无标题匹配的日志输出 |

### 3. ClaudeRPABridge测试

| 测试编号 | 测试场景 | 操作 | 预期结果 |
|----------|----------|------|---------|
| TC-201 | 方法复用 | 发送消息 | _inject_with_retry来自基类 |
| TC-202 | 流程完整性 | 发送测试消息 | 完成整个流程，消息被处理 |
| TC-203 | 窗口定位 | 发送消息 | 窗口定位信息包含method字段 |

### 4. 集成测试

| 测试编号 | 测试场景 | 操作 | 预期结果 |
|----------|----------|------|---------|
| TC-301 | 完整流程 - 有PID有效 | 发送消息到有有效会话的对话 | 成功注入，method='pid' |
| TC-302 | 完整流程 - PID无效但有session_id | 发送消息到PID无效的对话 | 成功注入，method='resume' |
| TC-303 | 完整流程 - 无会话信息 | 发送消息到新对话 | 成功注入，method='new' |
| TC-304 | Resume失败降级 | 模拟resume失败 | 降级到新会话，method='new' |

## 测试数据准备

### 1. 测试会话数据

| 字段 | 值 | 说明 |
|------|-----|------|
| bot_id | test_bot_123 | 测试机器人ID |
| chat_id | oc_test_chat_456 | 测试聊天ID |
| consumer_id | claude_code | 消费者ID |
| status | active | 会话状态 |
| pid | 12345 | 有效PID |
| consumer_session_id | test_session_789 | 有效会话ID |
| last_heartbeat | 当前时间 | 心跳时间 |

### 2. 无效会话数据

| 字段 | 值 | 说明 |
|------|-----|------|
| pid | 99999 | 无效PID（进程不存在） |
| consumer_session_id | invalid_session | 无效会话ID |

## 测试环境要求

| 项目 | 要求 |
|------|------|
| 操作系统 | macOS |
| Python版本 | 3.9+ |
| 依赖库 | lark-oapi, psutil, pytest |
| 终端应用 | Terminal 和 iTerm2 |
| 权限 | 执行AppleScript权限 |

## 测试执行计划

### 1. 执行顺序

1. 阶段1：接口兼容性测试（基础）
2. 阶段2：ClaudeWindowLocator测试（核心）
3. 阶段3：ClaudeRPABridge测试（整合）
4. 阶段4：集成测试（端到端）

### 2. 执行命令

```bash
# 运行所有测试
pytest -v

# 运行特定阶段测试
pytest -v tests/test_base_rpa.py
pytest -v tests/test_claude_code_locator.py
pytest -v tests/test_claude_code_main.py
pytest -v tests/test_v3_0_adjustment.py

# 运行覆盖率报告
pytest --tb=short --cov=src.processors --cov-report=term-missing --cov-report=html
```

## 验收标准

| 验收项 | 通过条件 |
|--------|---------|
| 功能完整性 | 所有测试用例通过 |
| 接口兼容性 | 其他RPA实现不受影响 |
| 无标题降级 | 无标题匹配相关的日志 |
| 基类方法使用 | 使用基类的 `_inject_with_retry()` 和 `_get_gateway_session()` |
| 流程正确性 | 符合v3.0的流程设计 |

## 问题处理

### 1. 测试失败处理流程

1. 记录失败的测试用例编号和错误信息
2. 定位问题所在的代码段
3. 分析失败原因
4. 修复问题
5. 重新执行该测试用例
6. 如果有依赖关系，重新执行相关测试

### 2. 严重问题回滚

如果发现严重问题影响系统稳定性：

1. 停止测试
2. 执行回滚计划
3. 恢复到v3.1版本
4. 分析问题原因
5. 重新设计解决方案

## 测试报告

### 报告格式

```
# PID会话绑定v3.0方案调整测试报告

## 测试概述

- 测试时间:
- 测试环境:
- 测试版本: v3.0

## 测试结果统计

| 阶段 | 测试用例数 | 通过数 | 失败数 | 通过率 |
|------|----------|------|--------|-------|
| 接口兼容性 | x | x | x | xx% |
| ClaudeWindowLocator | x | x | x | xx% |
| ClaudeRPABridge | x | x | x | xx% |
| 集成测试 | x | x | x | xx% |
| **总计** | **x** | **x** | **x** | **xx%** |

## 失败测试用例

| 测试编号 | 测试场景 | 错误信息 | 处理状态 |
|----------|----------|---------|---------|
| TC-xxx | 场景描述 | 错误信息 | 待处理/已修复 |

## 总结与建议

...
```

### 报告要求

1. 详细记录每个阶段的测试结果
2. 明确记录失败的测试用例和错误信息
3. 包含覆盖率报告（如果可能）
4. 提供测试建议和问题处理建议

## 参考文档

1. PID会话绑定v3.0方案调整计划
2. 飞书文档v3.0内容
3. 代码修改前的v3.1实现
