---
title: MCP send_message Bug 报告
source: docs/reports/bug_report_20260324.md
type: report
status: active
version: "1.0"
created: 2026-03-24
updated: 2026-03-24
owner: astra
project: astra_gateway
---

# Bug 报告：MCP send_message 失败

## 问题描述
MCP `send_message` 工具发送消息时失败，错误：`'SendMessage' object has no attribute 'message_id'`

## 根本原因

### Bug 位置
**文件**: `src/services/channels/feishu/sender.py`
**行号**: 第 95 行

### 错误代码
```python
def _resolve_receiver(self, message: SendMessage) -> tuple[Optional[str], Optional[str], Optional[SendResult]]:
    """解析接收者，空时返回成功结果（静默跳过）"""
    receiver_type, receiver_id = message.get_receiver()
    if not receiver_id:
        logger.info("FeishuSender: 没有可用的 target (chat_id/open_id)，触发全链路【静默跳过】")
        return None, None, SendResult.success_result(
            message_id=message.message_id or "msg_silent_skip",  # ❌ SendMessage 没有 message_id 属性
            platform_message_id="silent_skip_no_target"
        )
    return receiver_type, receiver_id, None
```

### 问题分析
1. `SendMessage` 类（定义在 `src/services/channels/base/channel_sender.py`）**没有** `message_id` 属性
2. 当 `chat_id` 未传递或解析失败时，`_resolve_receiver` 尝试访问 `message.message_id`
3. 导致 `AttributeError: 'SendMessage' object has no attribute 'message_id'`

## 修复方案

### 方案 1（推荐）
直接移除对 `message.message_id` 的访问：

```python
# 修改前
return None, None, SendResult.success_result(
    message_id=message.message_id or "msg_silent_skip",
    platform_message_id="silent_skip_no_target"
)

# 修改后
return None, None, SendResult.success_result(
    message_id="msg_silent_skip",
    platform_message_id="silent_skip_no_target"
)
```

### 方案 2（不推荐）
给 `SendMessage` 类添加 `message_id` 属性

**不推荐原因**：
- `SendMessage` 表示待发送的消息，发送前还没有 message_id
- message_id 是发送成功后由平台返回的

## 触发条件

1. MCP 调用时未传递 `chat_id` 参数
2. 数据库中没有找到有效的默认绑定（chat_id 为 None 或 "default"）
3. 触发静默跳过逻辑

## 相关问题
- 部分 bot 的 chat_id 已过期（如 `feed_bot_b`, `invest`）
- 需要更新这些 bot 的绑定关系
