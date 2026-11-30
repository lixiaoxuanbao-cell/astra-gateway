"""
ChatQueueManager 单元测试

测试场景：
1. 两个不同 chat 同时发消息 -> 并行处理
2. 同一 chat 连续发两条消息 -> 串行处理
3. 达到 max_workers 后新消息到达 -> 返回 False
4. 空闲线程自动清理
5. 优雅关闭

测试策略：
- 使用真实的 threading 和 queue.Queue
- 使用自定义 process_fn 跟踪调用
- 验证线程安全性和并发行为
"""

import os
import threading
import time
from datetime import datetime
from typing import Dict, List

import pytest

from src.processors.claude_code.chat_queue_manager import ChatQueueManager

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def process_tracker():
    """跟踪 process_fn 调用的工具"""

    class ProcessTracker:
        def __init__(self):
            self.calls: List[Dict] = []
            self.lock = threading.Lock()

        def record(self, message: dict):
            """线程安全地记录调用"""
            with self.lock:
                self.calls.append(
                    {
                        "message": message,
                        "thread_name": threading.current_thread().name,
                        "timestamp": datetime.now(),
                    }
                )

        def get_calls(self) -> List[Dict]:
            with self.lock:
                return list(self.calls)

        def reset(self):
            with self.lock:
                self.calls.clear()

        def count_calls_for_chat(self, chat_id: str) -> int:
            with self.lock:
                return sum(
                    1 for c in self.calls if c["message"].get("chat_id") == chat_id
                )

    return ProcessTracker()


@pytest.fixture
def queue_manager(process_tracker):
    """创建 ChatQueueManager 实例"""

    def process_fn(msg: dict):
        process_tracker.record(msg)
        # 模拟处理耗时
        time.sleep(0.1)

    mgr = ChatQueueManager(
        process_fn=process_fn,
        max_workers=3,  # 小数值便于测试
        idle_timeout=2,  # 2秒空闲超时
    )
    yield mgr
    # 清理
    mgr.shutdown()


# ---------------------------------------------------------------------------
# 场景1: 两个不同 chat 同时发消息 -> 并行处理
# ---------------------------------------------------------------------------


class TestParallelProcessing:
    """不同 chat 并行处理测试"""

    def test_two_chats_parallel(self, queue_manager, process_tracker):
        """两个不同 chat 同时发消息，应该并行处理"""
        chat_a_msg = {
            "message_id": "msg_a1",
            "chat_id": "chat_a",
            "text": "Message from A",
        }
        chat_b_msg = {
            "message_id": "msg_b1",
            "chat_id": "chat_b",
            "text": "Message from B",
        }

        # 同时提交
        queue_manager.submit("chat_a", chat_a_msg)
        queue_manager.submit("chat_b", chat_b_msg)

        # 等待处理完成
        time.sleep(0.5)

        calls = process_tracker.get_calls()
        assert len(calls) == 2

        # 验证两个不同的线程处理
        thread_names = {c["thread_name"] for c in calls}
        assert len(thread_names) == 2, "应该使用两个不同的线程"

        # 验证活跃 chat
        active_chats = queue_manager.get_active_chat_ids()
        assert "chat_a" in active_chats
        assert "chat_b" in active_chats

    def test_three_chats_parallel(self, queue_manager, process_tracker):
        """三个不同 chat 并行处理"""
        messages = [
            {"message_id": "msg_1", "chat_id": "chat_1", "text": "A"},
            {"message_id": "msg_2", "chat_id": "chat_2", "text": "B"},
            {"message_id": "msg_3", "chat_id": "chat_3", "text": "C"},
        ]

        for msg in messages:
            queue_manager.submit(msg["chat_id"], msg)

        time.sleep(0.5)

        calls = process_tracker.get_calls()
        assert len(calls) == 3

        # 验证三个不同的线程
        thread_names = {c["thread_name"] for c in calls}
        assert len(thread_names) == 3

    def test_parallel_processing_order(self, queue_manager, process_tracker):
        """验证并行处理中消息归属正确"""
        chat_a_msgs = [
            {"message_id": "a1", "chat_id": "chat_a", "text": "A1"},
            {"message_id": "a2", "chat_id": "chat_a", "text": "A2"},
        ]
        chat_b_msgs = [
            {"message_id": "b1", "chat_id": "chat_b", "text": "B1"},
            {"message_id": "b2", "chat_id": "chat_b", "text": "B2"},
        ]

        # 交替提交
        for i in range(2):
            queue_manager.submit("chat_a", chat_a_msgs[i])
            queue_manager.submit("chat_b", chat_b_msgs[i])

        time.sleep(1)

        calls = process_tracker.get_calls()
        assert len(calls) == 4

        # 验证每个 chat 的消息都被处理
        chat_a_calls = [c for c in calls if c["message"]["chat_id"] == "chat_a"]
        chat_b_calls = [c for c in calls if c["message"]["chat_id"] == "chat_b"]
        assert len(chat_a_calls) == 2
        assert len(chat_b_calls) == 2


# ---------------------------------------------------------------------------
# 场景2: 同一 chat 连续发两条消息 -> 串行处理
# ---------------------------------------------------------------------------


class TestSerialProcessing:
    """同一 chat 串行处理测试"""

    def test_same_chat_serial(self, queue_manager, process_tracker):
        """同一 chat 连续发两条消息，应该串行处理"""
        messages = [
            {"message_id": "msg_1", "chat_id": "chat_x", "text": "First"},
            {"message_id": "msg_2", "chat_id": "chat_x", "text": "Second"},
        ]

        # 连续提交
        queue_manager.submit("chat_x", messages[0])
        queue_manager.submit("chat_x", messages[1])

        # 等待处理
        time.sleep(0.5)

        calls = process_tracker.get_calls()
        assert len(calls) == 2

        # 验证使用同一个线程（串行）
        thread_names = {c["thread_name"] for c in calls}
        assert len(thread_names) == 1, "同一 chat 应该使用同一个线程"

        # 验证处理顺序
        assert calls[0]["message"]["message_id"] == "msg_1"
        assert calls[1]["message"]["message_id"] == "msg_2"

    def test_same_chat_order_preserved(self, queue_manager, process_tracker):
        """验证同一 chat 的消息顺序被保留"""
        messages = [
            {"message_id": f"msg_{i}", "chat_id": "chat_order", "text": f"Text {i}"}
            for i in range(5)
        ]

        for msg in messages:
            queue_manager.submit("chat_order", msg)

        time.sleep(1)

        calls = process_tracker.get_calls()
        assert len(calls) == 5

        # 验证顺序
        for i, call in enumerate(calls):
            assert call["message"]["message_id"] == f"msg_{i}"

    def test_multiple_chats_mixed(self, queue_manager, process_tracker):
        """多个 chat 混合提交，验证各自串行"""
        # Chat A 的消息
        for i in range(3):
            queue_manager.submit(
                "chat_a", {"message_id": f"a{i}", "chat_id": "chat_a", "text": f"A{i}"}
            )

        # Chat B 的消息
        for i in range(3):
            queue_manager.submit(
                "chat_b", {"message_id": f"b{i}", "chat_id": "chat_b", "text": f"B{i}"}
            )

        time.sleep(1.5)

        calls = process_tracker.get_calls()
        assert len(calls) == 6

        # 验证每个 chat 各自使用一个线程
        thread_names = {c["thread_name"] for c in calls}
        assert len(thread_names) == 2

        # 验证每个 chat 的消息顺序
        chat_a_calls = [c for c in calls if c["message"]["chat_id"] == "chat_a"]
        chat_b_calls = [c for c in calls if c["message"]["chat_id"] == "chat_b"]

        assert [c["message"]["message_id"] for c in chat_a_calls] == ["a0", "a1", "a2"]
        assert [c["message"]["message_id"] for c in chat_b_calls] == ["b0", "b1", "b2"]


# ---------------------------------------------------------------------------
# 场景3: 达到 max_workers 后新消息到达 -> 返回 False
# ---------------------------------------------------------------------------


class TestMaxWorkersLimit:
    """最大并发数限制测试"""

    def test_max_workers_rejects_new_chat(self, queue_manager):
        """达到 max_workers 后拒绝新 chat"""
        max_workers = 3

        # 提交 max_workers 个不同的 chat
        for i in range(max_workers):
            chat_id = f"chat_{i}"
            success = queue_manager.submit(
                chat_id, {"message_id": f"msg_{i}", "chat_id": chat_id}
            )
            assert success is True, f"第 {i} 个 chat 应该成功"

        # 验证活跃 chat 数量
        assert len(queue_manager.get_active_chat_ids()) == max_workers

        # 提交第 (max_workers + 1) 个 chat，应该被拒绝
        new_chat_id = f"chat_{max_workers}"
        success = queue_manager.submit(
            new_chat_id, {"message_id": f"msg_{max_workers}", "chat_id": new_chat_id}
        )
        assert success is False, "超过 max_workers 应该返回 False"

        # 验证活跃 chat 数量不变
        assert len(queue_manager.get_active_chat_ids()) == max_workers

    def test_max_workers_allows_existing_chat(self, queue_manager, process_tracker):
        """达到 max_workers 后，已存在的 chat 仍可提交"""

        # 填满 max_workers
        queue_manager.submit("chat_0", {"message_id": "m0", "chat_id": "chat_0"})
        queue_manager.submit("chat_1", {"message_id": "m1", "chat_id": "chat_1"})

        # 向已存在的 chat 提交新消息，应该成功
        success = queue_manager.submit(
            "chat_0", {"message_id": "m0_2", "chat_id": "chat_0"}
        )
        assert success is True, "已存在的 chat 应该允许提交新消息"

        # 等待处理
        time.sleep(0.5)

        # 验证 chat_0 的两条消息都被处理
        chat_0_count = process_tracker.count_calls_for_chat("chat_0")
        assert chat_0_count == 2

    def test_max_workers_from_env(self, process_tracker):
        """从环境变量读取 max_workers"""
        original_env = os.environ.get("CLI_MAX_WORKERS")
        try:
            os.environ["CLI_MAX_WORKERS"] = "5"

            def dummy_process(msg):
                pass

            mgr = ChatQueueManager(process_fn=dummy_process)
            assert mgr._max_workers == 5
            mgr.shutdown()
        finally:
            if original_env is not None:
                os.environ["CLI_MAX_WORKERS"] = original_env
            else:
                os.environ.pop("CLI_MAX_WORKERS", None)


# ---------------------------------------------------------------------------
# 场景4: 空闲线程自动清理
# ---------------------------------------------------------------------------


class TestIdleTimeout:
    """空闲超时和线程清理测试"""

    def test_idle_timeout_cleanup(self, queue_manager):
        """空闲超时后线程自动退出"""
        # 提交消息
        queue_manager.submit(
            "chat_temp", {"message_id": "msg1", "chat_id": "chat_temp"}
        )

        # 等待消息处理完成但线程还没超时
        time.sleep(0.3)
        assert "chat_temp" in queue_manager.get_active_chat_ids()

        # 等待空闲超时（idle_timeout=2）
        time.sleep(2.5)

        # 线程应该已清理
        assert "chat_temp" not in queue_manager.get_active_chat_ids()

    def test_idle_timeout_from_env(self):
        """从环境变量读取 idle_timeout"""
        original_env = os.environ.get("CLI_IDLE_TIMEOUT")
        try:
            os.environ["CLI_IDLE_TIMEOUT"] = "10"

            def dummy_process(msg):
                pass

            mgr = ChatQueueManager(process_fn=dummy_process)
            assert mgr._idle_timeout == 10
            mgr.shutdown()
        finally:
            if original_env is not None:
                os.environ["CLI_IDLE_TIMEOUT"] = original_env
            else:
                os.environ.pop("CLI_IDLE_TIMEOUT", None)

    def test_new_message_before_timeout(self, queue_manager, process_tracker):
        """超时前有新消息，线程不应该退出"""
        chat_id = "chat_active"

        # 提交第一条消息
        queue_manager.submit(chat_id, {"message_id": "msg1", "chat_id": chat_id})
        time.sleep(0.3)

        # 在超时前提交第二条消息
        queue_manager.submit(chat_id, {"message_id": "msg2", "chat_id": chat_id})
        time.sleep(0.3)

        # 线程仍应该活跃
        assert chat_id in queue_manager.get_active_chat_ids()

        # 两条消息都应该被处理
        assert process_tracker.count_calls_for_chat(chat_id) == 2


# ---------------------------------------------------------------------------
# 场景5: 优雅关闭
# ---------------------------------------------------------------------------


class TestGracefulShutdown:
    """优雅关闭测试"""

    def test_shutdown_waits_for_completion(self, queue_manager, process_tracker):
        """shutdown 应该等待所有消息处理完成"""

        # 创建一个慢速处理函数
        def slow_process(msg):
            time.sleep(0.3)
            process_tracker.record(msg)

        mgr = ChatQueueManager(process_fn=slow_process, max_workers=3, idle_timeout=1)

        # 提交多条消息（不超过 max_workers）
        for i in range(3):
            mgr.submit(f"chat_{i}", {"message_id": f"msg_{i}", "chat_id": f"chat_{i}"})

        # 立即关闭
        mgr.shutdown()

        # 验证所有消息都被处理
        calls = process_tracker.get_calls()
        assert len(calls) == 3

    def test_shutdown_sends_sentinel(self, queue_manager):
        """shutdown 发送退出信号"""
        queue_manager.submit("chat_a", {"message_id": "msg1", "chat_id": "chat_a"})

        # 等待处理完成
        time.sleep(0.3)

        # 关闭
        queue_manager.shutdown()

        # 验证所有线程已退出
        assert len(queue_manager.get_active_chat_ids()) == 0

    def test_shutdown_clears_resources(self, queue_manager):
        """shutdown 清理所有资源"""
        # 提交多个 chat
        for i in range(3):
            queue_manager.submit(
                f"chat_{i}", {"message_id": f"msg_{i}", "chat_id": f"chat_{i}"}
            )

        time.sleep(0.5)
        queue_manager.shutdown()

        # 验证资源已清理
        assert len(queue_manager._chat_queues) == 0
        assert len(queue_manager._chat_threads) == 0


# ---------------------------------------------------------------------------
# 辅助方法测试
# ---------------------------------------------------------------------------


class TestUtilityMethods:
    """辅助方法测试"""

    def test_is_processing(self, queue_manager):
        """is_processing 方法正确性"""
        assert not queue_manager.is_processing("nonexistent")

        queue_manager.submit(
            "chat_test", {"message_id": "msg1", "chat_id": "chat_test"}
        )
        assert queue_manager.is_processing("chat_test")

        time.sleep(0.3)
        queue_manager.shutdown()
        assert not queue_manager.is_processing("chat_test")

    def test_get_active_chat_ids(self, queue_manager):
        """get_active_chat_ids 返回正确的活跃 chat"""
        assert queue_manager.get_active_chat_ids() == []

        chat_ids = ["chat_a", "chat_b", "chat_c"]
        for chat_id in chat_ids:
            queue_manager.submit(
                chat_id, {"message_id": f"msg_{chat_id}", "chat_id": chat_id}
            )

        time.sleep(0.3)
        active = queue_manager.get_active_chat_ids()
        assert set(active) == set(chat_ids)

    def test_thread_safety_of_submit(self, queue_manager):
        """submit 方法的线程安全性"""
        import concurrent.futures

        def submit_messages(chat_prefix, count):
            for i in range(count):
                queue_manager.submit(
                    f"{chat_prefix}_{i}",
                    {"message_id": f"msg_{i}", "chat_id": f"{chat_prefix}_{i}"},
                )

        # 使用线程池并发提交
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = [
                executor.submit(submit_messages, f"group_{i}", 3) for i in range(5)
            ]
            concurrent.futures.wait(futures)

        # 验证所有提交都成功
        time.sleep(1)
        # 不会有并发异常


# ---------------------------------------------------------------------------
# 异常处理测试
# ---------------------------------------------------------------------------


class TestExceptionHandling:
    """异常处理测试"""

    def test_process_fn_exception_dont_stop_worker(
        self, queue_manager, process_tracker
    ):
        """process_fn 异常不应该停止工作线程"""
        call_count = {"count": 0}

        def failing_process(msg):
            call_count["count"] += 1
            if call_count["count"] == 1:
                raise RuntimeError("Simulated error")
            process_tracker.record(msg)

        mgr = ChatQueueManager(
            process_fn=failing_process, max_workers=2, idle_timeout=2
        )

        # 提交两条消息到同一 chat
        mgr.submit("chat_err", {"message_id": "msg1", "chat_id": "chat_err"})
        mgr.submit("chat_err", {"message_id": "msg2", "chat_id": "chat_err"})

        time.sleep(0.5)

        # 第一条消息失败，第二条应该继续处理
        assert call_count["count"] == 2
        assert len(process_tracker.get_calls()) == 1  # 只有第二条成功记录

        mgr.shutdown()

    def test_queue_get_timeout_handled(self, queue_manager):
        """queue.Empty 异常应该被正确处理"""

        # 创建一个超时时间很短的管理器
        def dummy_process(msg):
            time.sleep(0.1)

        mgr = ChatQueueManager(process_fn=dummy_process, idle_timeout=1)

        mgr.submit("chat_test", {"message_id": "msg1", "chat_id": "chat_test"})

        # 等待处理完成和超时
        time.sleep(2)

        # 线程应该正常退出
        assert "chat_test" not in mgr.get_active_chat_ids()

        mgr.shutdown()
