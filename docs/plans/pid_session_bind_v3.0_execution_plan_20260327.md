---
title: PID会话绑定v3.0方案执行计划
source: docs/plans/pid_session_bind_v3.0_execution_plan_20260327.md
type: plan
status: active
version: "1.0"
created: 2026-03-27
updated: 2026-03-27
owner: astra
---

# PID会话绑定v3.0方案执行计划

## 概述

本执行计划用于指导从v3.1方案调整到v3.0方案（修改基类）的实施过程。

**方案选择**: 方案A（v3.0，修改基类）
**目标**: 统一RPA架构，在BaseRPABridge中添加会话上下文支持

## 阶段划分

### 阶段1：基类接口扩展（P0，必须完成）
**目标**: 实现v3.0要求的基类接口修改

**文件修改**:
1. `src/processors/base_rpa.py`
   - 修改 `find_target_window()` 签名，添加 `session` 可选参数
   - 新增 `_get_gateway_session()` 会话查询方法
   - 修改 `_inject_with_retry()` 传递session参数

**验证**:
- 接口兼容性（可选参数不破坏现有实现）
- 会话查询功能正常

### 阶段2：ClaudeWindowLocator接口调整（P0，必须完成）
**目标**: 调整到v3.0的接口标准

**文件修改**:
1. `src/processors/claude_code/locator.py`
   - 修改 `find_window()` 签名，接收 `GatewaySession` 对象
   - 修改 `select_new_session_strategy()` 签名
   - 修改 `_resume_session()` 签名
   - 移除标题匹配降级逻辑

**验证**:
- `find_window(session)` 功能正常
- PID定位失败时直接新开终端
- 无标题匹配降级逻辑

### 阶段3：ClaudeRPABridge清理与整合（P0，必须完成）
**目标**: 清理重复代码，优化流程

**文件修改**:
1. `src/processors/claude_code/__main__.py`
   - 删除重写的 `_inject_with_retry()` 方法（复用基类）
   - 修改 `find_target_window()` 接收session参数
   - 优化流程整合

**验证**:
- 流程正常工作
- 基类方法被正确调用

### 阶段4：测试验证（P0，必须完成）
**目标**: 确保所有功能正常

**验证内容**:
- 接口兼容性验证（其他RPA不受影响）
- 现有功能回归测试
- v3.0新增功能测试

**测试文件**:
- `tests/test_v3_0_adjustment.py`（新增）
- `tests/test_claude_code_locator.py`（更新）
- `tests/test_base_rpa.py`（更新）

### 阶段5：文档更新（P1，建议完成）
**目标**: 更新所有相关文档

**文件修改**:
1. `docs/INDEX.md`
   - 添加新文档
   - 更新旧文档状态
2. `docs/design/unified_pid_window_design_20260326.md`
   - 更新状态为active
3. `docs/plans/pid_session_bind_flow_plan_20260326.md`
   - 更新为v3.0内容

## 任务拆分（详细任务清单）

### 阶段1任务（基类接口扩展）
1. 分析当前基类结构
2. 设计新接口方案
3. 修改 `find_target_window()` 签名
4. 实现 `_get_gateway_session()` 方法
5. 修改 `_inject_with_retry()` 方法
6. 基础测试

### 阶段2任务（ClaudeWindowLocator调整）
1. 调整 `find_window()` 签名
2. 调整 `select_new_session_strategy()` 签名
3. 调整 `_resume_session()` 签名
4. 移除标题匹配降级逻辑
5. 功能测试

### 阶段3任务（ClaudeRPABridge清理）
1. 删除重复的 `_inject_with_retry()`
2. 修改 `find_target_window()` 方法
3. 优化流程整合
4. 集成测试

### 阶段4任务（测试验证）
1. 创建测试框架
2. 编写接口兼容性测试
3. 编写功能回归测试
4. 执行测试并修复问题

### 阶段5任务（文档更新）
1. 更新 docs/INDEX.md
2. 更新其他相关文档
3. 验证文档一致性

## 资源分配

| 阶段 | 主要负责人 | 辅助人员 | 预计时间 |
|------|-----------|---------|---------|
| 1 | 架构师 | 开发工程师 | 2小时 |
| 2 | 开发工程师 | 测试工程师 | 3小时 |
| 3 | 开发工程师 | 架构师 | 2小时 |
| 4 | 测试工程师 | 开发工程师 | 4小时 |
| 5 | 文档工程师 | 架构师 | 1小时 |

## 风险评估

| 风险 | 影响 | 概率 | 缓解措施 |
|------|------|------|----------|
| 基类修改影响其他RPA实现 | 高 | 低 | 使用可选参数，保持向后兼容 |
| 流程优化引入bug | 中 | 中 | 详细测试，分阶段实施 |
| 接口调整困难 | 中 | 低 | 充分的设计和测试 |

## 回滚计划

1. **阶段1问题**: 回滚 base_rpa.py 的修改
2. **阶段2-3问题**: 回滚 locator.py 和 __main__.py 的修改
3. **完全回滚**: 恢复到调整前的v3.1版本

## 验收标准

### 功能验收
- 基类接口按v3.0要求修改
- 无标题匹配降级逻辑
- PID定位失败时直接新开终端
- 接口兼容其他RPA实现

### 测试验收
- 接口兼容性测试通过
- 所有v3.1功能正常
- 新功能测试通过

### 文档验收
- docs/INDEX.md 已更新
- 执行计划文档已创建
- 测试方案已制定
