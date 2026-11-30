---
title: 飞书文档镜像服务设计（本地 md → 飞书只读镜像）
source: docs/design/feishu_doc_mirror_design_20260825.md
type: design
status: active
version: "1.0"
created: 2026-08-25
updated: 2026-08-25
owner: astra
project: astra_gateway
---

# 飞书文档镜像服务设计

> 本文档为补录：功能已在生产运行（2026-08-24 起），此处固化设计与验证结论。

## 背景与定位

全局协作规则要求"分析报告 md 持久化 → 飞书文档推送"。此前靠人工/临时脚本，
现固化为自动链路：

**本地 Markdown 是唯一事实来源，飞书文档只是移动端阅读的只读镜像。**

核心承诺：**同一本地文件始终映射同一篇飞书文档** —— 首次创建，之后原地重写
（清空子块 + 重新填充），阅读链接稳定不变。

## 链路架构

```
Claude 会话中 Write/Edit 完成 .md
    ↓ PostToolUse hook 拉起 transcript_watcher
transcript_watcher.sync_md_docs（检测已成功的 md 编写）
    ↓ POST /api/v1/messages/send_doc（consumer API 凭证）
FeishuDocService
    ├─ 映射表 data/md_doc_map.json（file_path → doc_id，不进 git）
    ├─ 首次：DocumentCreator 建文档（可选归档文件夹 FEISHU_DOC_FOLDER_TOKEN）
    └─ 再次：原地重写（列子块→批量删→重新填充）
```

## 模块职责

| 模块 | 职责 |
|------|------|
| `src/services/feishu_doc_service.py` | 映射管理 + 创建/重写编排 + 失败降级重建（链接变更时告警） |
| `src/api/v1/messages.py` `send_doc` | REST 端点，API 凭证鉴权 |
| `channels/feishu/converter/creator/` | md→飞书块转换（复用既有 DocumentCreator，新增 folder_token） |
| `scripts/cleanup_feishu_docs.py` | 运维清理脚本 |

## 关键决策

1. **原地重写优先，重建降级**：列子块/批量删除权限受限时自动降级为删除重建，
   链接会变并记告警日志。
2. **运行时状态不进 git**：`data/md_doc_map.json` 已加入 .gitignore。
3. **同步过滤**：仅同步 `$HOME` 下、≤2MB、非 `.claude/.git/node_modules/.venv`
   目录的 md（watcher 侧 `_md_syncable`）。
4. **失败重试上限**：单个文件 3 次失败后放弃（watcher 侧状态机）。

## 权限矩阵（2026-08-24 实测，应用 cli_xxxxxxxxxxxxxxxx）

| 能力 | 状态 |
|------|------|
| 创建文档 / 写内容块 | ✅ |
| 列子块 / 批量删除子块 / 改标题 | 已验证可用（失败自动降级重建） |
| 列云空间 / 删除文档 / 移入文件夹（drive） | ✅（2026-08-25 开通后冒烟 App 清理已验证） |

## 验证记录

- 单元测试：`tests/test_feishu_doc_service.py`（映射/创建/重写/降级路径）
- 生产证据：映射表 16 个文件；2026-08-25 09:02 成功同步
  `docs/design/example_doc.md`
  → https://open.feishu.cn/docx/<EXAMPLE_DOC_ID>

## 遗留事项

- watcher 侧 `sync_md_docs` 与本服务的幂等配合依赖 tool_use_id 状态文件
  （`/tmp/tw_md_synced_<hash>`），机器重启后会重推（同文档原地重写，幂等无害）。
