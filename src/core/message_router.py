"""
消息路由引擎模块

负责将接收到的消息路由到正确的消费者或发送到目标渠道。

设计原则：
1. 基于 bot_id 和 consumer_id 的智能路由
2. 支持跨渠道路由（预留）
3. 可配置的路由规则
4. 完整的路由日志和监控
5. 不可变数据模式

使用示例：
    from src.core.message_router import MessageRouter, RouteRule

    router = MessageRouter.get_instance()

    # 添加路由规则
    router.add_rule(RouteRule(
        rule_id="rule1",
        bot_id="feishu_astra",
        consumer_id="cons_skill_radar",
        priority=1
    ))

    # 路由消息
    target = router.route_message(bot_id="feishu_astra", message_data={...})
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from functools import total_ordering
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class RouteAction(str, Enum):
    """路由动作枚举"""

    FORWARD = "forward"  # 转发到消费者
    SEND = "send"  # 发送到渠道
    BROADCAST = "broadcast"  # 广播到多个目标
    DISCARD = "discard"  # 丢弃消息
    TRANSFORM = "transform"  # 转换后路由


@total_ordering
@dataclass(frozen=True)
class RouteRule:
    """
    路由规则数据类（不可变）

    定义消息如何路由的规则。

    属性：
        rule_id: 规则唯一标识符
        bot_id: 源 Bot ID（"*" 表示匹配所有）
        consumer_id: 目标消费者 ID（"*" 表示匹配所有）
        channel_code: 渠道代码（可选）
        priority: 优先级（数字越小优先级越高）
        action: 路由动作
        conditions: 匹配条件（可选）
        transform: 转换函数（可选）
        enabled: 是否启用
        metadata: 额外元数据
    """

    rule_id: str
    bot_id: str = "*"
    consumer_id: str = "*"
    channel_code: Optional[int] = None
    priority: int = 100
    action: RouteAction = RouteAction.FORWARD
    conditions: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def matches(
        self,
        bot_id: str,
        consumer_id: Optional[str] = None,
        message_data: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        检查规则是否匹配

        参数：
            bot_id: Bot ID
            consumer_id: 消费者 ID（可选）
            message_data: 消息数据（可选）

        返回：
            bool: 是否匹配
        """
        if not self.enabled:
            return False

        # 检查 Bot ID
        if self.bot_id != "*" and self.bot_id != bot_id:
            return False

        # 检查消费者 ID
        if consumer_id and self.consumer_id != "*" and self.consumer_id != consumer_id:
            return False

        # 检查额外条件
        if self.conditions and message_data:
            for key, value in self.conditions.items():
                if message_data.get(key) != value:
                    return False

        return True

    def __lt__(self, other: "RouteRule") -> bool:
        """优先级比较（用于排序）"""
        if not isinstance(other, RouteRule):
            return NotImplemented
        return self.priority < other.priority

    def __eq__(self, other: object) -> bool:
        """规则相等比较"""
        if not isinstance(other, RouteRule):
            return NotImplemented
        return self.rule_id == other.rule_id

    def __hash__(self) -> int:
        """规则哈希值"""
        return hash(self.rule_id)


@dataclass(frozen=True)
class RouteTarget:
    """
    路由目标数据类（不可变）

    描述消息的最终目标。

    属性：
        target_type: 目标类型（consumer, channel, webhook）
        target_id: 目标 ID（消费者 ID、渠道代码、Webhook URL）
        channel_code: 渠道代码（可选）
        message_transform: 消息转换函数（可选）
        metadata: 额外元数据
    """

    target_type: str
    target_id: str
    channel_code: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RouteResult:
    """
    路由结果数据类（不可变）

    描述路由操作的结果。

    属性：
        success: 是否成功
        matched_rule_id: 匹配的规则 ID
        targets: 目标列表
        error_message: 错误消息（如果有）
        routed_at: 路由时间
    """

    success: bool
    matched_rule_id: Optional[str]
    targets: List[RouteTarget] = field(default_factory=list)
    error_message: Optional[str] = None
    routed_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "success": self.success,
            "matched_rule_id": self.matched_rule_id,
            "targets": [
                {
                    "target_type": t.target_type,
                    "target_id": t.target_id,
                    "channel_code": t.channel_code,
                    "metadata": t.metadata,
                }
                for t in self.targets
            ],
            "error_message": self.error_message,
            "routed_at": self.routed_at.isoformat(),
        }


@dataclass(frozen=True)
class RouteLog:
    """
    路由日志数据类（不可变）

    记录路由操作的详细信息。

    属性：
        log_id: 日志 ID
        bot_id: 源 Bot ID
        consumer_id: 消费者 ID（可选）
        rule_id: 匹配的规则 ID
        action: 执行的动作
        targets: 目标列表
        success: 是否成功
        error_message: 错误消息（如果有）
        timestamp: 时间戳
    """

    log_id: str
    bot_id: str
    consumer_id: Optional[str]
    rule_id: Optional[str]
    action: RouteAction
    targets: List[RouteTarget]
    success: bool
    error_message: Optional[str]
    timestamp: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "log_id": self.log_id,
            "bot_id": self.bot_id,
            "consumer_id": self.consumer_id,
            "rule_id": self.rule_id,
            "action": self.action.value,
            "targets": [t.target_id for t in self.targets],
            "success": self.success,
            "error_message": self.error_message,
            "timestamp": self.timestamp.isoformat(),
        }


class MessageRouter:
    """
    消息路由器（单例模式 + 线程安全）

    根据配置的规则将消息路由到正确的目标。

    设计模式：
    - 单例模式：确保全局只有一个实例
    - 线程安全：使用线程锁保护共享状态
    - 责任链模式：按优先级匹配规则

    使用方式：
        router = MessageRouter.get_instance()

        # 添加规则
        router.add_rule(rule)

        # 路由消息
        result = router.route(
            bot_id="feishu_astra",
            consumer_id="cons_skill_radar",
            message_data={...}
        )
    """

    _instance: Optional[MessageRouter] = None
    _lock: threading.Lock = threading.Lock()

    def __new__(cls) -> MessageRouter:
        """实现单例模式"""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        """初始化路由器"""
        if self._initialized:
            return

        # 路由规则集合（按优先级排序）
        self._rules: List[RouteRule] = []

        # 路由日志（保留最近 N 条）
        self._logs: List[RouteLog] = []
        self._max_logs: int = 1000

        # 统计信息
        self._stats: Dict[str, int] = {
            "total_routed": 0,
            "success_count": 0,
            "failure_count": 0,
            "forward_count": 0,
            "send_count": 0,
            "broadcast_count": 0,
            "discard_count": 0,
        }

        # 线程锁
        self._rule_lock = threading.RLock()
        self._log_lock = threading.Lock()

        # 默认规则
        self._init_default_rules()

        self._initialized = True
        logger.info("消息路由器初始化完成")

    def _init_default_rules(self):
        """初始化默认路由规则"""
        # 默认转发规则
        default_rule = RouteRule(
            rule_id="default_forward",
            bot_id="*",
            consumer_id="*",
            priority=999,
            action=RouteAction.FORWARD,
            enabled=True,
        )
        self.add_rule(default_rule)

    @classmethod
    def get_instance(cls) -> MessageRouter:
        """
        获取单例实例

        返回：
            MessageRouter: 单例实例
        """
        return cls()

    def add_rule(self, rule: RouteRule) -> None:
        """
        添加路由规则

        参数：
            rule: 路由规则
        """
        with self._rule_lock:
            # 检查是否已存在
            if any(r.rule_id == rule.rule_id for r in self._rules):
                logger.warning(f"路由规则 {rule.rule_id} 已存在，将被覆盖")
                self._rules = [r for r in self._rules if r.rule_id != rule.rule_id]

            # 添加规则并按优先级排序
            self._rules.append(rule)
            self._rules.sort()

            logger.info(
                f"添加路由规则: {rule.rule_id} "
                f"(bot={rule.bot_id}, consumer={rule.consumer_id}, priority={rule.priority})"
            )

    def remove_rule(self, rule_id: str) -> bool:
        """
        移除路由规则

        参数：
            rule_id: 规则 ID

        返回：
            bool: 是否成功移除
        """
        with self._rule_lock:
            original_count = len(self._rules)
            self._rules = [r for r in self._rules if r.rule_id != rule_id]

            if len(self._rules) < original_count:
                logger.info(f"移除路由规则: {rule_id}")
                return True
            else:
                logger.warning(f"未找到路由规则: {rule_id}")
                return False

    def get_rule(self, rule_id: str) -> Optional[RouteRule]:
        """
        获取路由规则

        参数：
            rule_id: 规则 ID

        返回：
            Optional[RouteRule]: 路由规则，不存在返回 None
        """
        with self._rule_lock:
            for rule in self._rules:
                if rule.rule_id == rule_id:
                    return rule
            return None

    def list_rules(
        self,
        bot_id: Optional[str] = None,
        consumer_id: Optional[str] = None,
        enabled_only: bool = False,
    ) -> List[RouteRule]:
        """
        列出路由规则

        参数：
            bot_id: 过滤 Bot ID（可选）
            consumer_id: 过滤消费者 ID（可选）
            enabled_only: 只返回启用的规则

        返回：
            List[RouteRule]: 路由规则列表
        """
        with self._rule_lock:
            rules = self._rules.copy()

            if enabled_only:
                rules = [r for r in rules if r.enabled]

            if bot_id:
                rules = [r for r in rules if r.bot_id in (bot_id, "*")]

            if consumer_id:
                rules = [r for r in rules if r.consumer_id in (consumer_id, "*")]

            return rules

    def route(
        self,
        bot_id: str,
        consumer_id: Optional[str] = None,
        message_data: Optional[Dict[str, Any]] = None,
        channel_code: Optional[int] = None,
    ) -> RouteResult:
        """
        路由消息（核心方法）

        参数：
            bot_id: 源 Bot ID
            consumer_id: 消费者 ID（可选）
            message_data: 消息数据（可选）
            channel_code: 渠道代码（可选）

        返回：
            RouteResult: 路由结果
        """
        # 更新统计
        self._stats["total_routed"] += 1

        try:
            # 查找匹配的规则
            matched_rule = None
            targets = []

            with self._rule_lock:
                for rule in self._rules:
                    if rule.matches(bot_id, consumer_id, message_data):
                        matched_rule = rule
                        break

            if not matched_rule:
                # 使用默认规则
                matched_rule = self._get_default_rule()

            # 根据动作确定目标
            if matched_rule.action == RouteAction.FORWARD:
                # 转发到消费者
                target_consumer_id = (
                    consumer_id if consumer_id else matched_rule.consumer_id
                )
                if target_consumer_id and target_consumer_id != "*":
                    targets.append(
                        RouteTarget(
                            target_type="consumer",
                            target_id=target_consumer_id,
                            channel_code=channel_code,
                        )
                    )
                    self._stats["forward_count"] += 1

            elif matched_rule.action == RouteAction.SEND:
                # 发送到渠道
                if channel_code:
                    targets.append(
                        RouteTarget(
                            target_type="channel",
                            target_id=bot_id,
                            channel_code=channel_code,
                        )
                    )
                    self._stats["send_count"] += 1

            elif matched_rule.action == RouteAction.BROADCAST:
                # 广播（预留）
                self._stats["broadcast_count"] += 1

            elif matched_rule.action == RouteAction.DISCARD:
                # 丢弃
                self._stats["discard_count"] += 1

            # 记录日志
            self._log_route(
                bot_id=bot_id,
                consumer_id=consumer_id,
                rule_id=matched_rule.rule_id,
                action=matched_rule.action,
                targets=targets,
                success=True,
            )

            # 更新成功统计
            self._stats["success_count"] += 1

            return RouteResult(
                success=True, matched_rule_id=matched_rule.rule_id, targets=targets
            )

        except Exception as e:
            logger.error(f"路由失败: {e}", exc_info=True)

            # 记录失败日志
            self._log_route(
                bot_id=bot_id,
                consumer_id=consumer_id,
                rule_id=None,
                action=RouteAction.FORWARD,
                targets=[],
                success=False,
                error_message=str(e),
            )

            # 更新失败统计
            self._stats["failure_count"] += 1

            return RouteResult(
                success=False, matched_rule_id=None, error_message=str(e)
            )

    def _get_default_rule(self) -> RouteRule:
        """获取默认规则"""
        default_rule = self.get_rule("default_forward")
        if default_rule:
            return default_rule

        # 如果默认规则不存在，创建一个
        return RouteRule(
            rule_id="default_forward",
            bot_id="*",
            consumer_id="*",
            priority=999,
            action=RouteAction.FORWARD,
        )

    def _log_route(
        self,
        bot_id: str,
        consumer_id: Optional[str],
        rule_id: Optional[str],
        action: RouteAction,
        targets: List[RouteTarget],
        success: bool,
        error_message: Optional[str] = None,
    ) -> None:
        """
        记录路由日志

        参数：
            bot_id: 源 Bot ID
            consumer_id: 消费者 ID
            rule_id: 规则 ID
            action: 路由动作
            targets: 目标列表
            success: 是否成功
            error_message: 错误消息
        """
        import uuid

        log = RouteLog(
            log_id=f"route_{uuid.uuid4().hex[:16]}",
            bot_id=bot_id,
            consumer_id=consumer_id,
            rule_id=rule_id,
            action=action,
            targets=targets,
            success=success,
            error_message=error_message,
        )

        with self._log_lock:
            self._logs.append(log)

            # 限制日志数量
            if len(self._logs) > self._max_logs:
                self._logs = self._logs[-self._max_logs :]

        logger.debug(
            f"路由日志: bot={bot_id}, consumer={consumer_id}, "
            f"rule={rule_id}, action={action.value}, success={success}"
        )

    def get_logs(
        self,
        bot_id: Optional[str] = None,
        consumer_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[RouteLog]:
        """
        获取路由日志

        参数：
            bot_id: 过滤 Bot ID（可选）
            consumer_id: 过滤消费者 ID（可选）
            limit: 返回数量限制

        返回：
            List[RouteLog]: 路由日志列表
        """
        with self._log_lock:
            logs = self._logs.copy()

            if bot_id:
                logs = [log for log in logs if log.bot_id == bot_id]

            if consumer_id:
                logs = [log for log in logs if log.consumer_id == consumer_id]

            # 返回最新的 N 条
            return logs[-limit:]

    def get_stats(self) -> Dict[str, Any]:
        """
        获取统计信息

        返回：
            Dict[str, Any]: 统计信息
        """
        with self._rule_lock:
            with self._log_lock:
                return {
                    **self._stats,
                    "total_rules": len(self._rules),
                    "enabled_rules": sum(1 for r in self._rules if r.enabled),
                    "total_logs": len(self._logs),
                }

    def clear_logs(self) -> None:
        """清除所有日志"""
        with self._log_lock:
            self._logs.clear()
            logger.info("已清除路由日志")

    def reset_stats(self) -> None:
        """重置统计信息"""
        with self._rule_lock:
            self._stats = {
                "total_routed": 0,
                "success_count": 0,
                "failure_count": 0,
                "forward_count": 0,
                "send_count": 0,
                "broadcast_count": 0,
                "discard_count": 0,
            }
            logger.info("已重置路由统计")


# 便捷函数
def get_message_router() -> MessageRouter:
    """
    获取消息路由器单例

    返回：
        MessageRouter: 消息路由器实例
    """
    return MessageRouter.get_instance()
