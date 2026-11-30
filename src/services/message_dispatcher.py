"""
统一消息分发器

从 REST API (messages.py) 和 MCP Server (mcp_server.py) 中提取的
公共消息发送逻辑，消除约 120 行重复代码。

使用示例：
    dispatcher = MessageDispatcher(registry, security_manager, db)
    request = DispatchRequest(
        bot_id="my_bot",
        message_type="card",
        content='{"title": "标题", "content": "正文"}',
        consumer_id="consumer_xxx",
        source=DispatchSource.REST_API,
    )
    result = dispatcher.dispatch(request)
"""

import enum
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.exc import IntegrityError

from src.core.logging_config import get_logger
from src.core.message_router import (
    MessageRouter,
    RouteAction,
    RouteResult,
    get_message_router,
)
from src.core.registry import ConsumerRegistry
from src.core.security import SecurityManager
from src.models.mcp_idempotency import MCPIdempotency
from src.services.dispatch_errors import (
    ContentTooLargeError,
    DeliveryError,
    DiscardedByRouteError,
    InvalidMessageTypeError,
)
from src.services.sender_service import get_sender_service

logger = get_logger(__name__)

# 内容大小上限：1 MB
_MAX_CONTENT_SIZE = 1024 * 1024


# ---------------------------------------------------------------------------
# 枚举 & 数据类
# ---------------------------------------------------------------------------


class DispatchSource(enum.Enum):
    """消息来源"""

    REST_API = "rest_api"
    MCP = "mcp"
    INTERNAL = "internal"


@dataclass(frozen=True)
class DispatchRequest:
    """分发请求（不可变）"""

    # 必填
    bot_id: str
    message_type: str
    content: Any  # str / dict 均可
    consumer_id: str
    source: DispatchSource

    # 可选 - 路由 & 上下文
    chat_id: Optional[str] = None
    thread_id: Optional[str] = None
    file_path: Optional[str] = None
    thumbnail_path: Optional[str] = None  # 视频封面（缺省时渠道层自动抽取）
    duration_ms: Optional[int] = None  # 视频/音频时长毫秒（缺省时渠道层探测）
    sender_id: Optional[str] = None
    raw_content: Optional[str] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    request_id: Optional[str] = None
    parent_id: Optional[str] = None

    # 控制标志
    enable_idempotency: bool = True
    enable_audit: bool = True

    # 扩展元数据
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DispatchResult:
    """分发结果（不可变）"""

    success: bool
    message_id: Optional[str] = None
    platform_message_id: Optional[str] = None
    status: Optional[str] = None
    sent_at: Optional[datetime] = None
    error_message: Optional[str] = None
    is_idempotent_duplicate: bool = False


# ---------------------------------------------------------------------------
# 核心分发器
# ---------------------------------------------------------------------------


class MessageDispatcher:
    """
    统一消息分发器

    职责：
    0. 路由决策（通过 MessageRouter 匹配规则）
    1. 内容清理（XSS 防护）
    2. 内容大小校验
    3. 幂等去重
    4. 数据库记录
    5. 按消息类型投递到 SenderService
    6. 更新数据库状态
    7. 审计日志
    """

    # 支持的文件类消息类型
    _FILE_TYPES = frozenset({"image", "file", "video", "audio"})
    # 支持的所有消息类型
    _ALL_TYPES = frozenset({"text", "card"}) | _FILE_TYPES

    def __init__(
        self,
        registry: ConsumerRegistry,
        security_manager: SecurityManager,
        db_session: Any,
        router: Optional[MessageRouter] = None,
    ):
        self._registry = registry
        self._security = security_manager
        self._db = db_session
        self._router = router or get_message_router()

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------

    def dispatch(self, request: DispatchRequest) -> DispatchResult:
        """
        分发消息的完整流程

        参数:
            request: 分发请求

        返回:
            DispatchResult: 分发结果

        异常:
            ContentTooLargeError: 内容超过 1 MB
            DeliveryError: 飞书 API 投递失败
            InvalidMessageTypeError: 不支持的消息类型
        """
        # 0. 路由决策 — 通过 MessageRouter 匹配规则
        request, route_result = self._resolve_route(request)
        if route_result and not route_result.success:
            raise DiscardedByRouteError(route_result.error_message or "路由失败")

        # 1. 清理内容（XSS 防护）
        sanitized_content = self._sanitize_content(
            request.message_type, request.content
        )

        # 2. 校验内容大小
        self._validate_content_size(sanitized_content)

        # 3. 幂等检查
        if request.enable_idempotency:
            idempotent_result = self._check_idempotency(request)
            if idempotent_result is not None:
                return idempotent_result

        # 4-6. 记录 → 投递 → 回写。任一环节失败（含 _handle_result 抛
        # DeliveryError）时撤销幂等登记，让同参数重试立即可用；
        # 否则 60s 内重发被误判重复，且 watcher 类自动重试会把
        # "被拦截"误读为发送成功而丢消息
        try:
            message_record = self._record_message(request, sanitized_content)

            send_result = self._deliver(
                request.bot_id,
                request.message_type,
                sanitized_content,
                request.chat_id,
                request.file_path,
                request.parent_id,
                thumbnail_path=request.thumbnail_path,
                duration_ms=request.duration_ms,
            )

            dispatch_result = self._handle_result(message_record, send_result, request)
        except Exception:
            if request.enable_idempotency:
                self._clear_idempotency(request)
            raise

        # 7. 审计日志
        if request.enable_audit:
            self._log_audit(request, sanitized_content, dispatch_result)

        return dispatch_result

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _resolve_route(
        self, request: DispatchRequest
    ) -> Tuple[DispatchRequest, Optional[RouteResult]]:
        """
        通过 MessageRouter 解析路由规则

        返回:
            (可能更新了 consumer_id 的 request, 路由结果)
            如果路由动作为 DISCARD，返回 success=False 的 RouteResult。
        """
        message_data = {
            "message_type": request.message_type,
            "chat_id": request.chat_id,
            "source": request.source.value,
            **request.metadata,
        }

        route_result = self._router.route(
            bot_id=request.bot_id,
            consumer_id=request.consumer_id,
            message_data=message_data,
        )

        if not route_result.success:
            logger.warning(
                "路由匹配失败: bot=%s consumer=%s error=%s",
                request.bot_id,
                request.consumer_id,
                route_result.error_message,
            )
            return request, route_result

        # DISCARD 动作 — 直接丢弃
        matched_rule = (
            self._router.get_rule(route_result.matched_rule_id)
            if route_result.matched_rule_id
            else None
        )
        if matched_rule and matched_rule.action == RouteAction.DISCARD:
            logger.info(
                "消息被路由规则丢弃: rule=%s bot=%s consumer=%s",
                matched_rule.rule_id,
                request.bot_id,
                request.consumer_id,
            )
            return request, RouteResult(
                success=False,
                matched_rule_id=matched_rule.rule_id,
                error_message=f"消息被路由规则 {matched_rule.rule_id} 丢弃",
            )

        # 如果路由目标指定了不同的 consumer_id，创建新 request
        if route_result.targets:
            first_target = route_result.targets[0]
            if (
                first_target.target_type == "consumer"
                and first_target.target_id != request.consumer_id
            ):
                logger.info(
                    "路由重定向: consumer %s -> %s (rule=%s)",
                    request.consumer_id,
                    first_target.target_id,
                    route_result.matched_rule_id,
                )
                # 不可变 — 创建新 request
                request = DispatchRequest(
                    bot_id=request.bot_id,
                    message_type=request.message_type,
                    content=request.content,
                    consumer_id=first_target.target_id,
                    source=request.source,
                    chat_id=request.chat_id,
                    thread_id=request.thread_id,
                    file_path=request.file_path,
                    sender_id=request.sender_id,
                    raw_content=request.raw_content,
                    ip_address=request.ip_address,
                    user_agent=request.user_agent,
                    request_id=request.request_id,
                    parent_id=request.parent_id,
                    enable_idempotency=request.enable_idempotency,
                    enable_audit=request.enable_audit,
                    metadata={
                        **request.metadata,
                        "original_consumer_id": request.consumer_id,
                        "route_rule_id": route_result.matched_rule_id,
                    },
                )

        return request, route_result

    def _sanitize_content(self, message_type: str, content: Any) -> Any:
        """
        清理内容，防止 XSS

        - card 类型的 JSON 字符串先解析为 dict，不做 sanitize
        - 纯文本类型调用 SecurityManager.sanitize_input()
        """
        if message_type == "card" and isinstance(content, str):
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    return parsed
            except (json.JSONDecodeError, TypeError):
                # 解析失败视为纯文本，走 sanitize
                return self._security.sanitize_input(content)

        if isinstance(content, str):
            return self._security.sanitize_input(content)

        # dict 或其它类型直接透传
        return content

    def _validate_content_size(self, content: Any) -> None:
        """校验内容大小，超过 1 MB 抛出异常"""
        serialized = json.dumps(content) if isinstance(content, dict) else str(content)
        size = len(serialized)
        if size > _MAX_CONTENT_SIZE:
            raise ContentTooLargeError(size, _MAX_CONTENT_SIZE)

    @staticmethod
    def _idempotency_fingerprint(request: DispatchRequest) -> str:
        """构造请求指纹（排除凭证字段），登记与撤销共用同一算法"""
        hash_block = {
            "bot_id": request.bot_id,
            "message_type": request.message_type,
            "content": (
                request.content
                if isinstance(request.content, str)
                else json.dumps(request.content, sort_keys=True)
            ),
            "chat_id": request.chat_id,
            "thread_id": request.thread_id,
        }
        hash_str = f"dispatch:{json.dumps(hash_block, sort_keys=True)}"
        return hashlib.sha256(hash_str.encode()).hexdigest()

    def _clear_idempotency(self, request: DispatchRequest) -> None:
        """撤销本请求的幂等登记（投递失败时调用）。

        仅删除当前指纹的记录，不影响其他请求的防重窗口；
        删除失败仅记日志，不掩盖原始异常。
        """
        req_hash = self._idempotency_fingerprint(request)
        try:
            self._db.query(MCPIdempotency).filter(
                MCPIdempotency.request_hash == req_hash
            ).delete(synchronize_session=False)
            self._db.commit()
            logger.info(f"投递失败，已撤销幂等登记: {req_hash[:12]}")
        except Exception as exc:
            logger.warning(f"撤销幂等登记失败（不阻断）: {exc}")
            self._db.rollback()

    def _check_idempotency(self, request: DispatchRequest) -> Optional[DispatchResult]:
        """
        幂等检查（DB-backed）

        使用 PostgreSQL mcp_idempotency 表实现跨进程幂等，
        60 秒内完全相同的参数会被判定为重复请求。
        """
        ttl = 60  # 秒
        now = datetime.utcnow()
        req_hash = self._idempotency_fingerprint(request)

        try:
            # Purge expired records
            self._db.query(MCPIdempotency).filter(
                MCPIdempotency.expires_at < now
            ).delete(synchronize_session=False)

            # Check for existing non-expired record
            exists = (
                self._db.query(MCPIdempotency.id)
                .filter(
                    MCPIdempotency.request_hash == req_hash,
                    MCPIdempotency.expires_at > now,
                )
                .first()
                is not None
            )

            if exists:
                self._db.commit()
                logger.warning("幂等检查命中，跳过重复分发")
                return DispatchResult(
                    success=True,
                    message_id="msg_idempotent_duplicate_prevented",
                    platform_message_id="",
                    status="duplicate_suppressed",
                    is_idempotent_duplicate=True,
                )

            # Insert new record
            record = MCPIdempotency(
                request_hash=req_hash,
                created_at=now,
                expires_at=now + timedelta(seconds=ttl),
            )
            self._db.add(record)
            self._db.commit()

        except IntegrityError:
            # Concurrent insert — treat as duplicate
            self._db.rollback()
            logger.warning("幂等检查命中（并发冲突），跳过重复分发")
            return DispatchResult(
                success=True,
                message_id="msg_idempotent_duplicate_prevented",
                platform_message_id="",
                status="duplicate_suppressed",
                is_idempotent_duplicate=True,
            )
        except Exception as exc:
            logger.warning(f"幂等检查异常，降级跳过: {exc}")
            self._db.rollback()

        return None

    def _record_message(self, request: DispatchRequest, content: Any) -> Any:
        """调用 ConsumerRegistry.record_message() 写入数据库"""
        message_data: Dict[str, Any] = {
            "bot_id": request.bot_id,
            "message_type": request.message_type,
            "content": content,
            "target_chat_id": request.chat_id,
            "target_thread_id": request.thread_id,
        }

        # REST API 来源携带更多元数据
        if request.raw_content is not None:
            message_data["raw_content"] = request.raw_content
        if request.sender_id is not None:
            message_data["sender_id"] = request.sender_id
        if request.ip_address is not None:
            message_data["ip_address"] = request.ip_address
        if request.user_agent is not None:
            message_data["user_agent"] = request.user_agent
        if request.request_id is not None:
            message_data["request_id"] = request.request_id

        return self._registry.record_message(
            consumer_id=request.consumer_id,
            message_data=message_data,
        )

    @staticmethod
    def _parse_card_content(content: Any) -> Tuple[str, Optional[str]]:
        """
        解析 Card 内容，返回 (card_content, title)

        兼容以下输入：
        - JSON 字符串：'{"title": "T", "content": "C"}'
        - dict：{"title": "T", "content": "C"}
        - 纯文本字符串
        """
        # 如果是字符串，先尝试解析 JSON
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    content = parsed
            except (json.JSONDecodeError, TypeError):
                # 纯文本直接返回
                return content, None

        # dict 提取 title 和 content
        if isinstance(content, dict):
            title = content.get("title")
            card_content = content.get("content", str(content))
            return card_content, title

        return str(content), None

    def _deliver(
        self,
        bot_id: str,
        message_type: str,
        content: Any,
        chat_id: Optional[str],
        file_path: Optional[str],
        parent_id: Optional[str] = None,
        thumbnail_path: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> Any:
        """
        根据消息类型调用 SenderService 投递消息

        返回 SenderService 的 SendResult 对象
        """
        sender_service = get_sender_service()

        if message_type == "text":
            return sender_service.send_text(
                bot_id, str(content), chat_id=chat_id, parent_id=parent_id
            )

        if message_type == "card":
            card_content, title = self._parse_card_content(content)
            return sender_service.send_card(
                bot_id, card_content, title=title, chat_id=chat_id, parent_id=parent_id
            )

        # 文件类消息：image / file / video / audio
        if message_type in self._FILE_TYPES:
            if not file_path:
                raise InvalidMessageTypeError(f"{message_type} 类型需要 file_path 参数")

            from src.services.channels.base.channel_sender import (
                MessageType,
                SendMessage,
            )

            # 媒体可选参数仅携带已提供项，渠道层对缺省项自动探测/降级
            options: Dict[str, Any] = {}
            if thumbnail_path:
                options["thumbnail_path"] = thumbnail_path
            if duration_ms is not None:
                options["duration_ms"] = duration_ms

            m_type = MessageType(message_type)
            msg = SendMessage(
                message_type=m_type,
                content=str(content),
                file_path=file_path,
                chat_id=chat_id,
                options=options,
            )
            return sender_service.send(bot_id, msg)

        # 不支持的类型
        raise InvalidMessageTypeError(message_type)

    def _handle_result(
        self,
        message_record: Any,
        send_result: Any,
        request: DispatchRequest,
    ) -> DispatchResult:
        """
        处理投递结果：更新数据库状态，构造返回值

        投递失败时抛出 DeliveryError
        """
        if not send_result or not send_result.success:
            error_msg = (
                send_result.error_message
                if send_result
                else "Feishu API Delivery Failed"
            )
            message_record.mark_as_failed(error_msg)
            self._db.commit()
            raise DeliveryError(error_msg)

        # 静默跳过（无目标接收者）：如实记录 skipped，不冒充 sent
        result_status = getattr(send_result, "status", None)
        if getattr(result_status, "value", result_status) == "skipped":
            message_record.mark_as_skipped(
                reason=send_result.error_message or "no_target: 消息未投递"
            )
            self._db.commit()
            return DispatchResult(
                success=True,
                message_id=message_record.message_id,
                platform_message_id=send_result.platform_message_id,
                status=message_record.status,
                sent_at=None,
            )

        # 投递成功
        platform_message_id = getattr(send_result, "platform_message_id", None)
        message_record.mark_as_sent(feishu_message_id=platform_message_id)
        if platform_message_id:
            message_record.raw_content = json.dumps(
                {"platform_message_id": platform_message_id}
            )
        self._db.commit()

        return DispatchResult(
            success=True,
            message_id=message_record.message_id,
            platform_message_id=platform_message_id,
            status=message_record.status,
            sent_at=getattr(message_record, "sent_at", None),
        )

    def _log_audit(
        self,
        request: DispatchRequest,
        content: Any,
        result: DispatchResult,
    ) -> None:
        """记录审计日志"""
        try:
            # 计算内容大小
            serialized = (
                json.dumps(content) if isinstance(content, dict) else str(content)
            )
            content_size = len(serialized)

            self._registry._log_audit_event(
                consumer_id=request.consumer_id,
                action="message_sent",
                resource_type="message",
                resource_id=result.message_id,
                ip_address=request.ip_address,
                details={
                    "bot_id": request.bot_id,
                    "message_type": request.message_type,
                    "content_size": content_size,
                    "platform_message_id": result.platform_message_id,
                    "source": request.source.value,
                },
            )
        except Exception as exc:
            # 审计日志写入失败不应阻断主流程
            logger.warning(f"审计日志写入失败: {exc}")
