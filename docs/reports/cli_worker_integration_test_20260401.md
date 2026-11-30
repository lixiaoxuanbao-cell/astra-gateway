---
title: CLI Worker 集成测试报告
source: docs/reports/cli_worker_integration_test_20260401.md
type: report
status: active
version: "1.0"
created: 2026-04-01
updated: 2026-04-01
owner: astra
project: astra_gateway
review_cycle: quarterly
---

# CLI Worker 集成测试报告

## 执行时间
2026-04-01

## 测试结果

| 指标 | 结果 |
|------|------|
| 总测试数 | 16 |
| 通过数 | 16 |
| 失败数 | 0 |
| 执行时间 | 0.08s |
| 状态 | PASSED |

## 测试覆盖

### T9: 首次对话流程

| 测试 | 描述 | 验证点 | 状态 |
|------|------|--------|------|
| test_first_conversation_creates_new_session | 无 csid 新开 session | execute_cli 无 --resume, _bind_consumer_session 被调用 | PASSED |
| test_first_conversation_no_gateway_session | 无 GatewaySession | CLI 正常执行, 输出推送正常 | PASSED |
| test_first_conversation_output_truncation | 超长输出截断 | 输出超过 4000 字符截断, 添加截断提示 | PASSED |
| test_first_conversation_cli_no_session_id | CLI 返回无 session_id | _bind_consumer_session 不被调用 | PASSED |

### T10: Resume 流程

| 测试 | 描述 | 验证点 | 状态 |
|------|------|--------|------|
| test_resume_success_with_existing_csid | 有 csid resume 成功 | execute_cli 使用 --resume, csid 不变 | PASSED |
| test_resume_failed_then_new_session | resume 失败后新开 | 两次 execute_cli 调用, _bind_consumer_session 更新 csid | PASSED |
| test_resume_all_attempts_fail | 所有尝试失败 | 返回 False, 不推送输出 | PASSED |
| test_resume_with_none_csid_in_session | csid 为 None | 直接新开会话, 不尝试 resume | PASSED |

### T11: 多用户并发

| 测试 | 描述 | 验证点 | 状态 |
|------|------|--------|------|
| test_concurrent_users_no_race_condition | 两个用户同时发消息 | 路由不串, 各 csid 对应各 chat_id | PASSED |
| test_concurrent_new_sessions_unique_csid | 新用户独立 csid | 各自绑定独立 csid, 无串用 | PASSED |
| test_thread_safety_execute_cli_calls | 线程安全验证 | execute_cli 参数正确, 无串用 | PASSED |

### 边界场景

| 测试 | 描述 | 验证点 | 状态 |
|------|------|--------|------|
| test_empty_message_text | 空消息 | 不执行 CLI, 直接标记处理完成 | PASSED |
| test_whitespace_only_message | 仅空格消息 | strip() 后为空, 不执行 CLI | PASSED |
| test_cli_timeout_handling | CLI 超时 | 返回失败 CLIResult, 不崩溃 | PASSED |
| test_sender_service_failure | SenderService 失败 | 发送异常不影响流程 | PASSED |
| test_missing_bot_id_or_chat_id | 缺少参数 | _push_output 检查参数, 不发送 | PASSED |

## 测试策略

### Mock 策略
- `_get_gateway_session`: Mock 返回预设的 GatewaySession 对象
- `_bind_consumer_session`: Mock 验证绑定逻辑
- `execute_cli`: Mock 返回 CLIResult
- `SenderService`: Mock send_card 方法

### 为什么不使用真实数据库
- pytest 的 `db_session` fixture 使用事务隔离
- `_get_gateway_session` 使用独立的数据库连接
- 测试数据在事务中创建，worker 的独立连接无法看到
- Mock 策略更专注于逻辑流程验证

## 验收标准

| 标准 | 状态 |
|------|------|
| T9 场景有测试覆盖 | PASS |
| T10 场景有测试覆盖 | PASS |
| T11 场景有测试覆盖 | PASS |
| 无 race condition 验证 | PASS |
| 边界场景覆盖 | PASS |
| 所有测试通过 | PASS |

## 测试文件

```
tests/integration/test_cli_worker_integration.py
```

## 运行命令

```bash
# 运行所有集成测试
pytest tests/integration/test_cli_worker_integration.py -v --tb=short

# 运行 T9 场景
pytest tests/integration/test_cli_worker_integration.py -v -k "T9" --tb=short

# 运行 T10 场景
pytest tests/integration/test_cli_worker_integration.py -v -k "T10" --tb=short

# 运行 T11 场景
pytest tests/integration/test_cli_worker_integration.py -v -k "T11" --tb=short
```

## 结论

CLI Worker 集成测试全部通过，验证了：
1. 首次对话流程正确创建新 session 并绑定
2. Resume 流程正确处理成功/失败场景
3. 多用户并发无 race condition
4. 边界场景处理正确

## 下一步建议

1. 可考虑添加真实数据库的集成测试（需要解决事务隔离问题）
2. 可考虑添加端到端测试（需要真实 CLI 环境）
3. 可考虑添加性能测试（大量消息并发处理）