---
title: CLI Worker 并行处理设计方案 — 单 chat 串行 + 不同 chat 并行
source: docs/design/cli_parallel_chat_design_20260414.md
type: design
status: active
version: "1.0"
created: 2026-04-14
updated: 2026-04-14
owner: astra
project: astra_gateway
---

# CLI Worker 并行处理设计方案

## 1. 背景与问题

### 现状

`ClaudeCLIWorker.monitor()` 是单线程串行循环，所有 chat 的消息排队逐条处理：

```python
# base_rpa.py monitor()
while self._running:
    unprocessed = self.get_unprocessed_messages()   # 查 pending
    merged = merge_messages_by_window(unprocessed)   # 按 chat_id 合并
    for message in merged:                           # 逐条串行
        success = self.process_message(message)      # subprocess.run() 同步阻塞
        ...
    time.sleep(self.poll_interval)
```

### 问题

| # | 问题 | 影响 |
|---|------|------|
| 1 | **全串行** | 不同 chat 的消息也排队，效率低 |
| 2 | **10分钟超时误杀** | Chat A 处理耗时长，Chat B 排队等，超过 10 分钟被标记 timeout |
| 3 | **无超时限制后更严重** | `timeout=None` 后一条卡住，所有消息都排不上 |

### 测试验证结论

通过实际测试确认：

1. **Resume 秒级失败**：无效/过期 csid → 立即 returncode=1，不等 300s
2. **同 csid 并发不报错但混乱**：两个 `claude -p --resume <same_csid>` 并发，AI 看到两个请求混合在上下文中，回复内容混乱
3. **不同会话可并行**：不同 csid 的 `claude -p` 可以独立并行执行

**结论：同一 chat 的消息必须串行（共享 csid），不同 chat 可以并行（独立 csid）。**

## 2. 核心设计

### 架构图

```
monitor() 主线程
  │
  ├── poll pending 消息
  ├── merge by chat_id（已有逻辑）
  │
  └── submit 到 ChatQueueManager
         │
         ├── chat_A queue ──→ Thread-0 ──→ subprocess claude -p
         ├── chat_B queue ──→ Thread-1 ──→ subprocess claude -p
         └── chat_C queue ──→ Thread-2 ──→ subprocess claude -p
                                            (各跑各的，互不阻塞)
```

### 设计原则

- **每个 chat_id 一个独立队列 + 独立工作线程**：保证同 chat 串行
- **按需创建，空闲回收**：队列空 30s 后线程自动退出
- **最大并发限制**：默认 8，通过 `CLI_MAX_WORKERS` 环境变量配置
- **消息认领机制**：入队时标记 `processing`，避免被 10 分钟超时误杀
- **base_rpa.py 不动**：所有改动集中在 `claude_code/` 目录

## 3. 文件变更

| 文件 | 动作 | 说明 |
|------|------|------|
| `src/processors/claude_code/chat_queue_manager.py` | **新增** | 每个 chat 的队列 + 线程管理器 |
| `src/processors/claude_code/cli_worker.py` | **修改** | 覆写 monitor() / stop() / get_unprocessed_messages() |
| `src/processors/base_rpa.py` | **不动** | 完全不影响 RPA 模式 |

## 4. 详细设计

### 4.1 ChatQueueManager（新增）

文件：`src/processors/claude_code/chat_queue_manager.py`

```python
class ChatQueueManager:
    """每个 chat_id 独立队列 + 线程，不同 chat 并行处理"""

    _chat_queues: Dict[str, Queue]       # chat_id → 消息队列
    _chat_threads: Dict[str, Thread]     # chat_id → 工作线程
    _lock: threading.Lock                # 保护上述 dict
    _max_workers: int = 8                # 最大并发 chat 数
    _shutdown_event: threading.Event     # 优雅关闭信号
    _idle_timeout: int = 30              # 空闲线程退出时间（秒）

    def __init__(self, process_fn, max_workers=8, idle_timeout=30):
        """process_fn: 消息处理回调函数"""

    def submit(self, chat_id: str, message: dict) -> bool:
        """
        提交消息到对应 chat 的队列。
        - chat 无队列 → 创建队列 + 启动工作线程
        - 已有队列 → 入队（保证同 chat 串行）
        - 达到 max_workers → 返回 False（下轮 poll 重试）
        """

    def _worker(self, chat_id: str):
        """
        工作线程主体。
        - 循环: queue.get(timeout=30s) → process_fn(message)
        - 空队列 30s → 线程退出，清理 entries
        - shutdown sentinel (None) → 退出
        """

    def is_processing(self, chat_id: str) -> bool:
        """检查某个 chat 是否正在处理"""

    def get_active_chat_ids(self) -> List[str]:
        """获取当前活跃的 chat_id 列表"""

    def shutdown(self):
        """优雅关闭：发送 sentinel → 等待线程退出"""
```

### 4.2 ClaudeCLIWorker 修改

#### 4.2.1 覆写 `monitor()`

用 ChatQueueManager 替代串行 for 循环：

```python
def monitor(self):
    self._queue_mgr = ChatQueueManager(
        process_fn=self._process_in_thread,
        max_workers=int(os.environ.get("CLI_MAX_WORKERS", "8"))
    )
    while self._running:
        try:
            unprocessed = self.get_unprocessed_messages()
            if unprocessed:
                merged = merge_messages_by_window(unprocessed)
                for msg in merged:
                    self._claim_message(msg["message_id"])  # 防 timeout 误杀
                    ok = self._queue_mgr.submit(msg["chat_id"], msg)
                    if not ok:
                        self._release_claim(msg["message_id"])  # 提交失败，回退
                        logger.warning(f"Max workers reached, message {msg['message_id']} queued for retry")
            time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            break
        except Exception as e:
            logger.error(f"Monitor error: {e}", exc_info=True)
            time.sleep(5)
    self._queue_mgr.shutdown()
```

#### 4.2.2 覆写 `get_unprocessed_messages()`

解决 10 分钟超时误杀问题：

```python
def get_unprocessed_messages(self) -> list:
    """
    覆写基类方法：
    - 查 status in ("pending") 的消息
    - 跳过已被 claim（status=processing）的消息
    - processing 超过 60 分钟视为真正卡死，重置为 pending（安全网）
    """
    # 1. 查 pending 消息（同基类逻辑）
    # 2. 清理卡死的 processing 消息（>60分钟 → 重置为 pending）
    # 3. 返回 pending 消息列表
```

#### 4.2.3 新增 `_claim_message()` / `_release_claim()`

```python
def _claim_message(self, message_id: str):
    """消息入队前：status → processing，防止被超时误杀"""

def _release_claim(self, message_id: str):
    """提交队列失败时：status → pending 回退"""
```

#### 4.2.4 覆写 `stop()`

```python
def stop(self):
    if hasattr(self, '_queue_mgr'):
        self._queue_mgr.shutdown()
    super().stop()
```

#### 4.2.5 `_process_in_thread()`

工作线程调用的处理函数，封装现有 `process_message()` 逻辑，增加异常兜底：

```python
def _process_in_thread(self, message: dict):
    """工作线程回调：处理单条消息"""
    try:
        self.process_message(message)
    except Exception as e:
        # 兜底：确保消息不被卡在 processing 状态
        message_id = message.get("message_id")
        logger.error(f"Thread error for {message_id}: {e}", exc_info=True)
        self.mark_as_processed(message_id)
```

## 5. 线程安全分析

| 组件 | 线程安全 | 机制 |
|------|---------|------|
| `get_db_session()` | 是 | 每次调用创建新 SQLAlchemy Session |
| `SenderService.send_card()` | 是 | RLock 单例模式 |
| `execute_cli()` | 是 | 每次创建独立 subprocess 进程 |
| `_get_gateway_session()` | 是 | 每次创建新 DB Session |
| `_bind_consumer_session()` | 是 | 每次创建新 DB Session |
| `mark_as_processed()` | 是 | 每次创建新 DB Session |
| `_claimed_ids` set | 需保护 | `threading.Lock()` |
| `ChatQueueManager` 内部 | 是 | `queue.Queue` + `threading.Lock` |

## 6. 消息状态流转

```
pending（初始）
  │
  ├── monitor poll 拉取 → _claim_message()
  │     ↓
  ├── processing（已认领，在队列中等待/处理中）
  │     │
  │     ├── 处理成功 → mark_as_processed() → completed
  │     ├── 处理失败 → _push_error() + mark_as_processed() → completed
  │     └── 卡死超时（>60分钟）→ 重置为 pending（安全网）
  │
  └── 未被认领 + 超过10分钟 → timeout（基类原有逻辑）
```

## 7. 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `CLI_MAX_WORKERS` | `8` | 最大并发 chat 数 |
| `CLI_IDLE_TIMEOUT` | `30` | 空闲线程退出时间（秒） |
| `CLI_STUCK_THRESHOLD` | `3600` | processing 卡死检测阈值（秒） |

## 8. 验证方案

| # | 测试场景 | 预期结果 |
|---|---------|---------|
| 1 | 两个不同 chat 同时发消息 | 并行处理，日志显示两个线程同时运行 |
| 2 | 同一 chat 连续发两条消息 | 串行处理，第二条等第一条完成 |
| 3 | 一条处理中，11 分钟后另一条到达 | 不被 10 分钟超时误杀 |
| 4 | 达到 max_workers 后新消息到达 | 返回 False，下轮 poll 重试 |
| 5 | 查看 popover 正常启动和关闭 | 线程创建/清理日志正常 |
