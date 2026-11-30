"""
Chat Queue Manager - CLI Worker 并行处理核心组件

每个 chat_id 独立队列 + 独立工作线程，不同 chat 并行处理，同 chat 串行处理。
"""

import logging
import os
import queue
import threading
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class ChatQueueManager:
    """每个 chat_id 独立队列 + 线程，不同 chat 并行处理"""

    def __init__(
        self,
        process_fn: Callable[[dict], None],
        max_workers: Optional[int] = None,
        idle_timeout: Optional[int] = None,
    ):
        """初始化队列管理器

        Args:
            process_fn: 消息处理回调函数，接收单个消息字典
            max_workers: 最大并发 chat 数（默认从环境变量 CLI_MAX_WORKERS，默认 8）
            idle_timeout: 空闲线程退出时间（秒，默认从环境变量 CLI_IDLE_TIMEOUT，默认 30）
        """
        self._process_fn = process_fn
        self._max_workers = max_workers or int(os.environ.get("CLI_MAX_WORKERS", "8"))
        self._idle_timeout = idle_timeout or int(
            os.environ.get("CLI_IDLE_TIMEOUT", "30")
        )

        # 每个 chat_id 的队列和工作线程
        self._chat_queues: Dict[str, queue.Queue] = {}
        self._chat_threads: Dict[str, threading.Thread] = {}

        # 线程安全保护
        self._lock = threading.Lock()

        # 优雅关闭信号
        self._shutdown_event = threading.Event()

        logger.info(
            f"ChatQueueManager initialized: max_workers={self._max_workers}, "
            f"idle_timeout={self._idle_timeout}s"
        )

    def submit(self, chat_id: str, message: dict) -> bool:
        """提交消息到对应 chat 的队列

        Args:
            chat_id: 聊天 ID
            message: 消息字典

        Returns:
            bool: 提交成功返回 True，达到最大并发数返回 False
        """
        with self._lock:
            # 检查是否达到最大并发数
            if len(self._chat_threads) >= self._max_workers:
                # 如果该 chat 已经有线程，允许提交
                if chat_id not in self._chat_threads:
                    logger.warning(
                        f"Max workers ({self._max_workers}) reached, "
                        f"rejecting chat {chat_id}"
                    )
                    return False

            # 创建队列（如果不存在）
            if chat_id not in self._chat_queues:
                self._chat_queues[chat_id] = queue.Queue()
                logger.info(f"Created queue for chat {chat_id}")

            # 创建工作线程（如果不存在）
            if chat_id not in self._chat_threads:
                thread = threading.Thread(
                    target=self._worker,
                    args=(chat_id,),
                    name=f"ChatWorker-{chat_id[:8]}",
                    daemon=True,
                )
                self._chat_threads[chat_id] = thread
                thread.start()
                logger.info(f"Started worker thread for chat {chat_id}")

            # 入队消息
            self._chat_queues[chat_id].put(message)
            logger.debug(
                f"Message {message.get('message_id')} queued for chat {chat_id}, "
                f"queue size: {self._chat_queues[chat_id].qsize()}"
            )
            return True

    def _worker(self, chat_id: str) -> None:
        """工作线程主体

        循环: queue.get(timeout=idle_timeout) -> process_fn(message)
        空队列超时 -> 线程退出，清理 entries
        shutdown sentinel (None) -> 退出

        Args:
            chat_id: 聊天 ID
        """
        logger.info(f"Worker thread started for chat {chat_id}")

        msg_queue = self._chat_queues[chat_id]

        while not self._shutdown_event.is_set():
            try:
                # 等待消息，超时后退出
                message = msg_queue.get(timeout=self._idle_timeout)

                # 检查退出信号（sentinel）
                if message is None:
                    logger.debug(
                        f"Worker thread received shutdown signal for chat {chat_id}"
                    )
                    break

                message_id = message.get("message_id")
                logger.info(
                    f"Processing message {message_id} in chat {chat_id} "
                    f"(thread: {threading.current_thread().name})"
                )

                # 调用处理函数
                try:
                    self._process_fn(message)
                    logger.info(f"Message {message_id} processed successfully")
                except Exception as e:
                    logger.error(
                        f"Process function failed for message {message_id}: {e}",
                        exc_info=True,
                    )
                    # 不重新抛出异常，继续处理下一条消息

            except queue.Empty:
                # 空队列超时，线程退出
                logger.info(
                    f"Queue empty for {self._idle_timeout}s, "
                    f"worker thread exiting for chat {chat_id}"
                )
                break
            except Exception as e:
                logger.error(
                    f"Worker thread error for chat {chat_id}: {e}", exc_info=True
                )
                # 继续运行，不退出

        # 清理：移除队列和线程引用
        with self._lock:
            self._chat_queues.pop(chat_id, None)
            self._chat_threads.pop(chat_id, None)
            logger.info(f"Worker thread cleanup completed for chat {chat_id}")

    def is_processing(self, chat_id: str) -> bool:
        """检查某个 chat 是否正在处理

        Args:
            chat_id: 聊天 ID

        Returns:
            bool: 正在处理返回 True
        """
        with self._lock:
            return chat_id in self._chat_threads

    def get_active_chat_ids(self) -> List[str]:
        """获取当前活跃的 chat_id 列表

        Returns:
            活跃的 chat_id 列表
        """
        with self._lock:
            return list(self._chat_threads.keys())

    def shutdown(self) -> None:
        """优雅关闭：发送 sentinel -> 等待线程退出"""
        logger.info("Shutting down ChatQueueManager...")

        self._shutdown_event.set()

        # 发送退出信号到所有队列
        with self._lock:
            for chat_id, msg_queue in self._chat_queues.items():
                msg_queue.put(None)
                logger.debug(f"Sent shutdown signal to chat {chat_id}")

        # 等待所有线程退出（最多等待 30 秒）
        threads_to_join = list(self._chat_threads.values())
        for thread in threads_to_join:
            if thread.is_alive():
                thread.join(timeout=30)
                if thread.is_alive():
                    logger.warning(
                        f"Thread {thread.name} did not exit gracefully after 30s"
                    )
                else:
                    logger.debug(f"Thread {thread.name} exited gracefully")

        # 清空字典
        with self._lock:
            self._chat_queues.clear()
            self._chat_threads.clear()

        logger.info("ChatQueueManager shutdown completed")
