"""
JsonlParser 单元测试

测试场景：
1. 读取最后 N 行
2. 统计 assistant 消息数
3. 提取新增 assistant 消息
4. 安全解析 JSON
5. 异常处理（文件不存在、格式错误等）

使用真实的 Claude Code JSONL 数据结构：
- type: "user" | "assistant"
- message.role: "user" | "assistant"
- message.content: 数组格式 [{"type": "text", "text": "..."}]
"""

import json
from pathlib import Path

import pytest

from src.processors.jsonl_parser import JsonlParser


@pytest.fixture
def real_jsonl_samples() -> dict:
    """加载真实 JSONL 样本数据"""
    fixtures_path = (
        Path(__file__).parent.parent / "fixtures" / "real_jsonl_samples.json"
    )
    with open(fixtures_path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def real_jsonl_file(tmp_path, real_jsonl_samples) -> Path:
    """创建真实格式的 JSONL 文件"""
    jsonl_file = tmp_path / "real.jsonl"

    with open(jsonl_file, "w", encoding="utf-8") as f:
        for event in real_jsonl_samples["sample_events"]:
            f.write(json.dumps(event) + "\n")

    return jsonl_file


@pytest.fixture
def empty_jsonl(tmp_path) -> Path:
    """创建空 JSONL 文件"""
    jsonl_file = tmp_path / "empty.jsonl"
    jsonl_file.write_text("")
    return jsonl_file


@pytest.fixture
def malformed_jsonl(tmp_path) -> Path:
    """创建格式错误的 JSONL 文件"""
    jsonl_file = tmp_path / "malformed.jsonl"
    jsonl_file.write_text(
        '{"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "Hello"}]}}\n'
        "invalid json line\n"
        '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hi"}]}}\n'
    )
    return jsonl_file


@pytest.fixture
def large_jsonl(tmp_path) -> Path:
    """创建大型 JSONL 文件（100 行）"""
    jsonl_file = tmp_path / "large.jsonl"

    with open(jsonl_file, "w", encoding="utf-8") as f:
        for i in range(100):
            event = {
                "type": "assistant" if i % 2 == 0 else "user",
                "message": {
                    "role": "assistant" if i % 2 == 0 else "user",
                    "content": [
                        {
                            "type": "thinking",
                            "thinking": f"Thinking {i}",
                        },
                        {
                            "type": "text",
                            "text": f"Message {i}",
                        },
                    ],
                },
                "uuid": f"uuid-{i}",
                "timestamp": "2026-04-28T10:00:00Z",
                "sessionId": "session-1",
            }
            f.write(json.dumps(event) + "\n")

    return jsonl_file


@pytest.fixture
def mixed_content_jsonl(tmp_path) -> Path:
    """创建混合内容格式的 JSONL 文件（含 thinking 和 code）"""
    jsonl_file = tmp_path / "mixed.jsonl"
    jsonl_file.write_text(
        '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "Let me think"}, {"type": "text", "text": "First answer"}]}}\n'
        '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Code example:"}, {"type": "code", "code": "print(1)"}, {"type": "text", "text": "Done"}]}}\n'
    )
    return jsonl_file


@pytest.fixture
def legacy_jsonl(tmp_path) -> Path:
    """创建旧格式 JSONL 文件（向后兼容）"""
    jsonl_file = tmp_path / "legacy.jsonl"
    jsonl_file.write_text(
        '{"type": "assistant", "message": {"role": "assistant", "content": "Simple text content"}}\n'
        '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "New format"}]}}\n'
    )
    return jsonl_file


class TestJsonlParser:
    """JsonlParser 测试类"""

    def test_init_default(self):
        """测试默认初始化"""
        parser = JsonlParser()
        assert parser.encoding == "utf-8"

    def test_init_custom_encoding(self):
        """测试自定义编码初始化"""
        parser = JsonlParser(encoding="gbk")
        assert parser.encoding == "gbk"

    def test_read_last_n_lines_success(self, real_jsonl_file):
        """测试成功读取最后 N 行"""
        parser = JsonlParser()

        # 读取最后 2 行
        events = parser._read_last_n_lines(real_jsonl_file, n=2)

        assert len(events) == 2
        # 验证事件类型
        assert events[0]["type"] == "assistant"
        assert events[1]["type"] == "assistant"
        # 验证 UUID
        assert events[0]["uuid"] == "assistant-uuid-2"
        assert events[1]["uuid"] == "assistant-uuid-3"

    def test_read_last_n_lines_exceeds_file(self, real_jsonl_file):
        """测试读取行数超过文件行数"""
        parser = JsonlParser()

        # 文件只有 5 行，读取最后 10 行
        events = parser._read_last_n_lines(real_jsonl_file, n=10)

        assert len(events) == 5

    def test_read_last_n_lines_file_not_found(self, tmp_path):
        """测试文件不存在"""
        parser = JsonlParser()

        nonexistent = tmp_path / "nonexistent.jsonl"
        events = parser._read_last_n_lines(nonexistent, n=5)

        assert events == []

    def test_read_last_n_lines_empty_file(self, empty_jsonl):
        """测试空文件"""
        parser = JsonlParser()

        events = parser._read_last_n_lines(empty_jsonl, n=5)

        assert events == []

    def test_read_last_n_lines_malformed_json(self, malformed_jsonl):
        """测试格式错误的 JSONL（跳过无效行）"""
        parser = JsonlParser()

        events = parser._read_last_n_lines(malformed_jsonl, n=10)

        # 应该跳过无效行
        assert len(events) == 2
        assert events[0]["type"] == "user"
        assert events[1]["type"] == "assistant"

    def test_count_assistant_messages_success(self, real_jsonl_file):
        """测试成功统计 assistant 消息数"""
        parser = JsonlParser()

        count = parser._count_assistant_messages(real_jsonl_file)

        # real_jsonl_file 有 3 条 assistant 消息
        assert count == 3

    def test_count_assistant_messages_file_not_found(self, tmp_path):
        """测试统计不存在的文件"""
        parser = JsonlParser()

        nonexistent = tmp_path / "nonexistent.jsonl"
        count = parser._count_assistant_messages(nonexistent)

        assert count == 0

    def test_count_assistant_messages_empty_file(self, empty_jsonl):
        """测试统计空文件"""
        parser = JsonlParser()

        count = parser._count_assistant_messages(empty_jsonl)

        assert count == 0

    def test_count_assistant_messages_large_file(self, large_jsonl):
        """测试统计大型文件"""
        parser = JsonlParser()

        count = parser._count_assistant_messages(large_jsonl)

        # large_jsonl 有 50 条 assistant 消息（偶数行）
        assert count == 50

    def test_extract_new_assistant_reply_success(self, real_jsonl_file):
        """测试成功提取新增内容"""
        parser = JsonlParser()

        # 基线为 2，应该提取第 3 条 assistant 消息
        content = parser._extract_new_assistant_reply(real_jsonl_file, baseline_count=2)

        assert content is not None
        # 第 3 条 assistant 消息包含两部分文本
        assert "Here is a code example:" in content
        assert "This will print a greeting." in content

    def test_extract_new_assistant_reply_no_new(self, real_jsonl_file):
        """测试无新增内容"""
        parser = JsonlParser()

        # 基线为 3，没有新增内容
        content = parser._extract_new_assistant_reply(real_jsonl_file, baseline_count=3)

        assert content is None

    def test_extract_new_assistant_reply_baseline_zero(self, real_jsonl_file):
        """测试基线为 0（提取所有 assistant 消息）"""
        parser = JsonlParser()

        content = parser._extract_new_assistant_reply(real_jsonl_file, baseline_count=0)

        assert content is not None
        # 应该包含所有 3 条 assistant 消息的文本
        assert "I'm doing well, thank you for asking!" in content
        assert "Of course! I'd be happy to help you with Python." in content
        assert "Here is a code example:" in content

    def test_extract_new_assistant_reply_file_not_found(self, tmp_path):
        """测试提取不存在的文件"""
        parser = JsonlParser()

        nonexistent = tmp_path / "nonexistent.jsonl"
        content = parser._extract_new_assistant_reply(nonexistent, baseline_count=0)

        assert content is None

    def test_extract_new_assistant_reply_multiple_new_messages(self, large_jsonl):
        """测试提取多条新增消息"""
        parser = JsonlParser()

        # 基线为 40，应该提取后 10 条 assistant 消息
        content = parser._extract_new_assistant_reply(large_jsonl, baseline_count=40)

        assert content is not None
        # 验证包含新增消息
        assert "Message 80" in content
        assert "Message 98" in content

    def test_extract_new_assistant_reply_joins_messages(self, tmp_path):
        """测试多条消息用 \\n\\n 分隔"""
        parser = JsonlParser()

        # 创建包含多条 assistant 消息的文件
        jsonl_file = tmp_path / "multi.jsonl"
        jsonl_file.write_text(
            '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "First"}]}}\n'
            '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Second"}]}}\n'
            '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Third"}]}}\n'
        )

        content = parser._extract_new_assistant_reply(jsonl_file, baseline_count=0)

        assert content == "First\n\nSecond\n\nThird"

    def test_extract_new_assistant_reply_filters_thinking(self, mixed_content_jsonl):
        """测试过滤 thinking 类型，只保留 text"""
        parser = JsonlParser()

        content = parser._extract_new_assistant_reply(
            mixed_content_jsonl, baseline_count=0
        )

        assert content is not None
        # 应该包含文本，但不包含 thinking 内容
        assert "First answer" in content
        assert "Code example:" in content
        assert "Done" in content
        # thinking 内容不应该出现
        assert "Let me think" not in content
        # code 内容不应该出现（只提取 type=text）
        assert "print(1)" not in content

    def test_extract_new_assistant_reply_legacy_format(self, legacy_jsonl):
        """测试向后兼容旧格式"""
        parser = JsonlParser()

        content = parser._extract_new_assistant_reply(legacy_jsonl, baseline_count=0)

        assert content is not None
        # 旧格式（字符串 content）
        assert "Simple text content" in content
        # 新格式（数组 content）
        assert "New format" in content

    def test_safe_parse_json_success(self):
        """测试成功解析 JSON"""
        parser = JsonlParser()

        line = '{"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "Hello"}]}}'
        result = parser._safe_parse_json(line)

        assert result is not None
        assert result["type"] == "user"
        assert result["message"]["role"] == "user"

    def test_safe_parse_json_failure(self):
        """测试解析失败"""
        parser = JsonlParser()

        line = "invalid json"
        result = parser._safe_parse_json(line)

        assert result is None

    def test_safe_parse_json_empty_string(self):
        """测试解析空字符串"""
        parser = JsonlParser()

        result = parser._safe_parse_json("")

        assert result is None

    def test_validate_event_type_supported(self):
        """测试验证支持的事件类型"""
        parser = JsonlParser()

        assert parser.validate_event_type("user")
        assert parser.validate_event_type("assistant")
        assert parser.validate_event_type("system")
        assert parser.validate_event_type("tool")
        assert parser.validate_event_type("function")
        assert parser.validate_event_type("context")
        assert parser.validate_event_type("metadata")

    def test_validate_event_type_unsupported(self):
        """测试验证不支持的事件类型"""
        parser = JsonlParser()

        assert not parser.validate_event_type("unknown")
        assert not parser.validate_event_type("custom")

    def test_get_supported_event_types(self):
        """测试获取支持的事件类型"""
        parser = JsonlParser()

        types = parser.get_supported_event_types()

        assert len(types) == 7
        assert "user" in types
        assert "assistant" in types
        assert "system" in types
        assert "tool" in types
        assert "function" in types
        assert "context" in types
        assert "metadata" in types

    def test_read_last_n_lines_performance(self, large_jsonl):
        """测试读取性能（只读取最后 N 行）"""
        import time

        parser = JsonlParser()

        # 记录开始时间
        start = time.time()

        # 只读取最后 10 行
        events = parser._read_last_n_lines(large_jsonl, n=10)

        # 记录结束时间
        elapsed = time.time() - start

        assert len(events) == 10
        # 应该很快（< 0.1 秒）
        assert elapsed < 0.1

    def test_extract_text_from_event_with_text_content(self):
        """测试从事件中提取文本内容"""
        parser = JsonlParser()

        event = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "Thinking..."},
                    {"type": "text", "text": "Actual answer"},
                ],
            },
        }

        text = parser._extract_text_from_event(event)

        assert text == "Actual answer"

    def test_extract_text_from_event_with_multiple_text_parts(self):
        """测试提取多个文本部分"""
        parser = JsonlParser()

        event = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "First part"},
                    {"type": "code", "code": "code()"},
                    {"type": "text", "text": "Second part"},
                ],
            },
        }

        text = parser._extract_text_from_event(event)

        assert text == "First part Second part"

    def test_extract_text_from_event_no_text_content(self):
        """测试事件中没有文本内容"""
        parser = JsonlParser()

        event = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "Just thinking"},
                ],
            },
        }

        text = parser._extract_text_from_event(event)

        assert text is None

    def test_extract_text_from_event_no_message(self):
        """测试事件中没有 message 字段"""
        parser = JsonlParser()

        event = {
            "type": "assistant",
            "uuid": "test-uuid",
        }

        text = parser._extract_text_from_event(event)

        assert text is None

    def test_extract_text_from_event_legacy_string_content(self):
        """测试向后兼容旧格式（字符串 content）"""
        parser = JsonlParser()

        event = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": "Legacy string content",
            },
        }

        text = parser._extract_text_from_event(event)

        assert text == "Legacy string content"

    def test_extract_text_from_event_empty_content_array(self):
        """测试空 content 数组"""
        parser = JsonlParser()

        event = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [],
            },
        }

        text = parser._extract_text_from_event(event)

        assert text is None

    def test_extract_new_assistant_reply_with_code_blocks(self, tmp_path):
        """测试包含代码块的消息提取"""
        parser = JsonlParser()

        # 创建包含代码块的文件
        jsonl_file = tmp_path / "code.jsonl"
        event1 = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Here is the code:"},
                    {"type": "code", "code": 'def hello(): print("Hi")'},
                    {"type": "text", "text": "This function prints a greeting."},
                ],
            },
        }
        jsonl_file.write_text(json.dumps(event1) + "\n")

        content = parser._extract_new_assistant_reply(jsonl_file, baseline_count=0)

        assert content is not None
        # 应该包含文本，但不包含 code 内容
        assert "Here is the code:" in content
        assert "This function prints a greeting." in content
        # code 类型不应该被提取
        assert "def hello()" not in content

    def test_extract_new_assistant_reply_empty_text_field(self, tmp_path):
        """测试空 text 字段的处理"""
        parser = JsonlParser()

        # 创建包含空文本的文件
        jsonl_file = tmp_path / "empty_text.jsonl"
        jsonl_file.write_text(
            '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": ""}]}}\n'
            '{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Non-empty"}]}}\n'
        )

        content = parser._extract_new_assistant_reply(jsonl_file, baseline_count=0)

        # 应该跳过空文本
        assert content == "Non-empty"
