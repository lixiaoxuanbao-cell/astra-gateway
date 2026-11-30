"""测试 message_router 模块 — RouteRule / RouteResult / MessageRouter"""

import pytest

from src.core.message_router import (
    MessageRouter,
    RouteAction,
    RouteResult,
    RouteRule,
    RouteTarget,
)

# ---------------------------------------------------------------------------
# Fixture: 每个测试拿到一个干净的 MessageRouter 实例
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_singleton():
    """重置 MessageRouter 单例，确保测试隔离"""
    MessageRouter._instance = None
    yield
    MessageRouter._instance = None


@pytest.fixture()
def router() -> MessageRouter:
    return MessageRouter.get_instance()


# ---------------------------------------------------------------------------
# RouteRule.matches
# ---------------------------------------------------------------------------


class TestRouteRuleMatches:
    """RouteRule.matches 匹配逻辑"""

    def test_wildcard_matches_any_bot(self):
        rule = RouteRule(rule_id="r1", bot_id="*")
        assert rule.matches(bot_id="any_bot") is True

    def test_exact_bot_id_match(self):
        rule = RouteRule(rule_id="r1", bot_id="feishu_astra")
        assert rule.matches(bot_id="feishu_astra") is True
        assert rule.matches(bot_id="other_bot") is False

    def test_disabled_rule_never_matches(self):
        rule = RouteRule(rule_id="r1", bot_id="*", enabled=False)
        assert rule.matches(bot_id="any") is False

    def test_consumer_id_wildcard(self):
        rule = RouteRule(rule_id="r1", bot_id="*", consumer_id="*")
        assert rule.matches(bot_id="b1", consumer_id="c1") is True

    def test_consumer_id_exact(self):
        rule = RouteRule(rule_id="r1", bot_id="*", consumer_id="c1")
        assert rule.matches(bot_id="b1", consumer_id="c1") is True
        assert rule.matches(bot_id="b1", consumer_id="c2") is False

    def test_conditions_match(self):
        rule = RouteRule(
            rule_id="r1",
            bot_id="*",
            conditions={"msg_type": "text"},
        )
        assert rule.matches(bot_id="b1", message_data={"msg_type": "text"}) is True
        assert rule.matches(bot_id="b1", message_data={"msg_type": "image"}) is False

    def test_conditions_ignored_when_no_message_data(self):
        rule = RouteRule(rule_id="r1", bot_id="*", conditions={"msg_type": "text"})
        # message_data=None -> conditions 不检查 -> 匹配
        assert rule.matches(bot_id="b1") is True


# ---------------------------------------------------------------------------
# RouteRule ordering / equality
# ---------------------------------------------------------------------------


class TestRouteRuleOrdering:
    """RouteRule 排序和相等性"""

    def test_lower_priority_sorts_first(self):
        r1 = RouteRule(rule_id="r1", priority=1)
        r2 = RouteRule(rule_id="r2", priority=100)
        assert sorted([r2, r1]) == [r1, r2]

    def test_equality_by_rule_id(self):
        r1 = RouteRule(rule_id="same", priority=1)
        r2 = RouteRule(rule_id="same", priority=999)
        assert r1 == r2

    def test_hash_by_rule_id(self):
        r1 = RouteRule(rule_id="same", priority=1)
        r2 = RouteRule(rule_id="same", priority=999)
        assert hash(r1) == hash(r2)


# ---------------------------------------------------------------------------
# RouteResult
# ---------------------------------------------------------------------------


class TestRouteResult:
    """RouteResult 数据类"""

    def test_to_dict_success(self):
        target = RouteTarget(target_type="consumer", target_id="c1", channel_code=1)
        result = RouteResult(success=True, matched_rule_id="r1", targets=[target])
        d = result.to_dict()
        assert d["success"] is True
        assert d["matched_rule_id"] == "r1"
        assert len(d["targets"]) == 1
        assert d["targets"][0]["target_id"] == "c1"

    def test_to_dict_failure(self):
        result = RouteResult(
            success=False,
            matched_rule_id=None,
            error_message="something broke",
        )
        d = result.to_dict()
        assert d["success"] is False
        assert d["error_message"] == "something broke"


# ---------------------------------------------------------------------------
# MessageRouter — add / remove / get / list rules
# ---------------------------------------------------------------------------


class TestMessageRouterRuleManagement:
    """MessageRouter 规则增删查"""

    def test_default_rule_exists(self, router):
        rule = router.get_rule("default_forward")
        assert rule is not None
        assert rule.priority == 999

    def test_add_and_get_rule(self, router):
        rule = RouteRule(rule_id="custom_1", bot_id="bot_x", priority=10)
        router.add_rule(rule)
        fetched = router.get_rule("custom_1")
        assert fetched is not None
        assert fetched.bot_id == "bot_x"

    def test_add_duplicate_replaces(self, router):
        r1 = RouteRule(rule_id="dup", bot_id="old", priority=50)
        r2 = RouteRule(rule_id="dup", bot_id="new", priority=10)
        router.add_rule(r1)
        router.add_rule(r2)
        fetched = router.get_rule("dup")
        assert fetched.bot_id == "new"

    def test_remove_rule(self, router):
        rule = RouteRule(rule_id="to_remove", priority=5)
        router.add_rule(rule)
        assert router.remove_rule("to_remove") is True
        assert router.get_rule("to_remove") is None

    def test_remove_nonexistent_returns_false(self, router):
        assert router.remove_rule("ghost") is False

    def test_list_rules_filter_by_bot_id(self, router):
        router.add_rule(RouteRule(rule_id="a", bot_id="bot_x"))
        router.add_rule(RouteRule(rule_id="b", bot_id="bot_y"))
        rules = router.list_rules(bot_id="bot_x")
        rule_ids = {r.rule_id for r in rules}
        assert "a" in rule_ids
        # default_forward (bot_id="*") 也应匹配
        assert "default_forward" in rule_ids
        assert "b" not in rule_ids

    def test_list_rules_enabled_only(self, router):
        router.add_rule(RouteRule(rule_id="off", bot_id="*", enabled=False))
        enabled = router.list_rules(enabled_only=True)
        assert all(r.enabled for r in enabled)


# ---------------------------------------------------------------------------
# MessageRouter.route — 核心路由
# ---------------------------------------------------------------------------


class TestMessageRouterRoute:
    """MessageRouter.route 路由逻辑"""

    def test_route_forward_to_consumer(self, router):
        router.add_rule(
            RouteRule(
                rule_id="fwd",
                bot_id="bot_1",
                consumer_id="cons_1",
                priority=1,
                action=RouteAction.FORWARD,
            )
        )
        result = router.route(bot_id="bot_1", consumer_id="cons_1")
        assert result.success is True
        assert result.matched_rule_id == "fwd"
        assert len(result.targets) == 1
        assert result.targets[0].target_type == "consumer"

    def test_route_send_to_channel(self, router):
        router.add_rule(
            RouteRule(
                rule_id="send",
                bot_id="bot_1",
                priority=1,
                action=RouteAction.SEND,
            )
        )
        result = router.route(bot_id="bot_1", channel_code=1)
        assert result.success is True
        assert result.matched_rule_id == "send"
        assert len(result.targets) == 1
        assert result.targets[0].target_type == "channel"

    def test_route_discard(self, router):
        router.add_rule(
            RouteRule(
                rule_id="drop",
                bot_id="bot_1",
                priority=1,
                action=RouteAction.DISCARD,
            )
        )
        result = router.route(bot_id="bot_1")
        assert result.success is True
        assert result.matched_rule_id == "drop"
        assert result.targets == []

    def test_route_falls_back_to_default(self, router):
        result = router.route(bot_id="unknown_bot")
        assert result.success is True
        assert result.matched_rule_id == "default_forward"

    def test_route_priority_ordering(self, router):
        router.add_rule(
            RouteRule(
                rule_id="low", bot_id="*", priority=500, action=RouteAction.DISCARD
            )
        )
        router.add_rule(
            RouteRule(
                rule_id="high", bot_id="*", priority=1, action=RouteAction.FORWARD
            )
        )
        result = router.route(bot_id="any", consumer_id="c1")
        assert result.matched_rule_id == "high"

    def test_route_updates_stats(self, router):
        router.reset_stats()
        router.route(bot_id="b1", consumer_id="c1")
        stats = router.get_stats()
        assert stats["total_routed"] >= 1
        assert stats["success_count"] >= 1


# ---------------------------------------------------------------------------
# MessageRouter — logging / stats
# ---------------------------------------------------------------------------


class TestMessageRouterLogsAndStats:
    """MessageRouter 日志和统计"""

    def test_get_logs_empty_initially(self, router):
        router.clear_logs()
        assert router.get_logs() == []

    def test_route_creates_log_entry(self, router):
        router.clear_logs()
        router.route(bot_id="b1")
        logs = router.get_logs()
        assert len(logs) >= 1
        assert logs[-1].bot_id == "b1"

    def test_get_logs_filter_by_bot_id(self, router):
        router.clear_logs()
        router.route(bot_id="b1")
        router.route(bot_id="b2")
        logs = router.get_logs(bot_id="b1")
        assert all(log.bot_id == "b1" for log in logs)

    def test_reset_stats(self, router):
        router.route(bot_id="b1")
        router.reset_stats()
        stats = router.get_stats()
        assert stats["total_routed"] == 0
        assert stats["success_count"] == 0

    def test_stats_include_rule_counts(self, router):
        stats = router.get_stats()
        assert "total_rules" in stats
        assert "enabled_rules" in stats
        assert "total_logs" in stats
