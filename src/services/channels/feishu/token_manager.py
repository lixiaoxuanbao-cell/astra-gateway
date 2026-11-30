"""
飞书 API 客户端 — 基础设施层

Token 管理、连接测试、错误恢复、接收者解析。
所有上层 API 模块（message_api / media_api）依赖此模块。
"""

import logging
import threading
from typing import Any, Dict, Optional, Tuple

import lark_oapi as lark

from src.core.channels import ChannelCode

from .utils.error_recovery import (
    ErrorRecoveryManager,
    ErrorType,
    classify_error,
)
from .utils.rate_limiter import TokenBucket
from .utils.reconnect_manager import ReconnectManager

logger = logging.getLogger(__name__)


class TokenManager:
    """
    飞书客户端基础设施（线程安全 + 重试 + 错误恢复）

    职责：
    - lark Client 实例管理
    - 连接测试 / 重连
    - 错误分类与恢复
    - 接收者解析
    - 频控
    """

    channel_code = ChannelCode.FEISHU

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        chat_id: Optional[str] = None,
        timeout: int = 30,
        max_retries: int = 3,
    ):
        if not app_id or not app_secret:
            raise ValueError("app_id 和 app_secret 不能为空")

        self._app_id = app_id
        self._app_secret = app_secret
        self._chat_id = chat_id
        self._timeout = timeout
        self._max_retries = max_retries
        self._lock = threading.RLock()

        # 针对每个机器人实例设置独立的限流器
        self.rate_limiter = TokenBucket(capacity=5, fill_rate=3)

        # 创建 lark 客户端
        self.client = (
            lark.Client.builder()
            .app_id(app_id)
            .app_secret(app_secret)
            .timeout(timeout)
            .log_level(lark.LogLevel.INFO)
            .build()
        )

        # 连接级重试与错误恢复
        self._reconnect = ReconnectManager(
            test_func=self._test_connection,
            max_retries=5,
            base_delay=2,
        )
        self._error_recovery = ErrorRecoveryManager()
        self._reconnect.mark_connected()

        logger.info(f"Feishu API 客户端已初始化 " f"(chat_id: {chat_id or 'not set'})")

    @property
    def chat_id(self) -> Optional[str]:
        """获取默认聊天 ID"""
        with self._lock:
            return self._chat_id

    @property
    def lock(self) -> threading.RLock:
        """暴露锁供上层 API 模块使用"""
        return self._lock

    def test_connection(self):
        """测试飞书 API 连接（公开接口）"""
        self._test_connection()

    def _test_connection(self):
        """测试飞书 API 连接（供 ReconnectManager 回调）"""
        from lark_oapi.api.auth.v3 import (
            InternalAppAccessTokenRequest,
            InternalAppAccessTokenRequestBody,
        )

        req = (
            InternalAppAccessTokenRequest.builder()
            .request_body(
                InternalAppAccessTokenRequestBody.builder()
                .app_id(self._app_id)
                .app_secret(self._app_secret)
                .build()
            )
            .build()
        )
        resp = self.client.auth.v3.app_access_token.internal(req)
        if not resp.success():
            raise ConnectionError(f"连接测试失败: {resp.code} - {resp.msg}")

    def handle_api_error(self, error: Exception, method_name: str):
        """API 调用失败时的统一错误处理"""
        error_type = classify_error(error)
        self._error_recovery.handle_error(error, context=method_name)

        if error_type == ErrorType.NETWORK:
            self._reconnect.on_disconnect()
            logger.warning(f"[api_client] {method_name} 网络错误，触发重连...")
            self._reconnect.ensure_connection()

    def resolve_receiver(
        self,
        chat_id: Optional[str] = None,
        open_id: Optional[str] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        解析接收者

        返回：
            (receive_id_type, receive_id) 元组
        """
        if chat_id:
            return "chat_id", chat_id
        if open_id:
            return "open_id", open_id
        if self._chat_id:
            return "chat_id", self._chat_id
        return None, None

    def health_check(self) -> bool:
        """健康检查"""
        try:
            self._test_connection()
            return True
        except Exception as e:
            logger.warning(f"健康检查失败: {e}")
            return False

    def get_status(self) -> Dict[str, Any]:
        """获取客户端状态"""
        return {
            "channel_code": self.channel_code.value,
            "channel_name": self.channel_code.get_channel_name(self.channel_code.value),
            "chat_id": self._chat_id,
            "healthy": self.health_check(),
            "connection_state": self._reconnect.state.name,
            "error_history_count": len(self._error_recovery.history),
        }
