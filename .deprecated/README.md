# Deprecated Code Archive

此目录包含已废弃的旧架构代码，保留仅供参考。

## 归档时间

2026-04-27

## 归档原因

统一回复捕获架构 (v3.3.2) 上线后，以下文件被新架构替代：

## 归档文件清单

### RPA 回复捕获（旧架构）

- `src/processors/claude_code/rpa_reply_capture.py`
  - 旧功能：RPA 模式剪贴板注入 + JSONL 轮询捕获
  - 替代者：`src/processors/reply_capture_service.py` + `session_capture_queue.py`
  - 迁移日期：2026-04-27

## 新架构文档

参见：
- [统一回复捕获架构设计](../docs/design/unified_reply_capture_design_20260427.md)
- [迁移指南](../docs/ops/migration_guide_unified_capture_20260427.md)

## 注意

**请勿使用归档代码**：
- 这些文件仅保留用于历史参考和故障排查
- 新功能开发应使用新架构
- 维护工作不再支持归档代码
