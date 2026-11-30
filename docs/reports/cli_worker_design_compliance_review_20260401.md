---
title: CLI Worker 设计符合性审查报告
source: docs/reports/cli_worker_design_compliance_review_20260401.md
type: report
status: active
version: "1.0"
created: 2026-04-01
updated: 2026-04-01
owner: astra
project: astra_gateway
---

# CLI Worker 设计符合性审查报告

## 审查对象

- **设计文档**: `docs/design/cli_mode_routing_design_20260401.md`
- **实现代码**: `src/processors/claude_code/cli_worker.py`

## 审查结果汇总

| Severity | Count | Status |
|----------|-------|--------|
| CRITICAL | 0     | pass   |
| HIGH     | 3     | warn   |
| MEDIUM   | 2     | info   |
| LOW      | 1     | note   |

**Verdict**: WARNING — 3 HIGH issues should be resolved before merge.

## 符合项 (✅)

| 设计要求 | 实现位置 | 符合程度 |
|----------|----------|----------|
| 继承 BaseRPABridge | 第 41 行 | ✅ 完全符合 |
| 使用 SenderService | 第 56 行 | ✅ 完全符合 |
| execute_cli 命令构建 | 第 110 行 | ✅ 符合 + 增强 |
| execute_cli 返回 CLIResult | 第 129-165 行 | ✅ 完全符合 |
| process_message 流程 | 第 169-208 行 | ✅ 符合 9.2 节 |
| _push_output 截断 | 第 245-247 行 | ✅ 完全符合 |

## HIGH 级问题

### 1. 缺少消息去重机制

**问题**: `process_message` 未继承基类去重逻辑，可能导致消息重复处理。

**影响**: 并发场景下同一消息可能被多次执行 CLI 命令。

**建议**: 添加 `if message_id in self._processing_messages: return True`

### 2. 缺少安全红线注入

**问题**: CLI 模式跳过了基类的 `safety_suffix` 安全提醒。

**影响**: AI 可能在 CLI 模式下静默修改代码，违反安全纪律。

**建议**: 调用 `assemble_injection_text()` 或手动注入 safety_suffix。

### 3. 缺少 path_assembler 文本组装

**问题**: 无法处理附件消息 (图片/文件等)。

**影响**: 发送图片/文件时 CLI Worker 无法正确处理。

**建议**: 调用 `assemble_injection_text(text, attachments, project_root, context)`

## MEDIUM 级问题

### 4. _bind_consumer_session 缺少首次绑定检查

**问题**: 每次都更新 consumer_session_id，不区分首次/后续。

**建议**: 添加 `if session and not session.consumer_session_id:` 条件。

### 5. 失败消息未标记已处理

**问题**: CLI 执行失败会反复重试。

**建议**: 失败时也调用 `mark_as_processed(message_id)`。

## 修复建议

**方案 A**: 重构 process_message 继承基类逻辑，仅覆盖注入部分。

**方案 B**: 在 CLI process_message 中添加缺失的三个安全机制。

## 结论

核心 CLI 执行逻辑符合设计文档，但存在 3 个 HIGH 级安全问题，建议合并前修复。
