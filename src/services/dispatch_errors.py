"""
统一消息分发异常体系

所有分发相关的异常都继承自 DispatchError，
调用方可统一捕获 DispatchError 后按 error_code 分类处理。
"""


class DispatchError(Exception):
    """分发错误基类"""

    def __init__(self, message: str, error_code: str):
        super().__init__(message)
        self.message = message
        self.error_code = error_code


class ContentTooLargeError(DispatchError):
    """内容超过大小限制"""

    def __init__(self, size: int, max_size: int):
        super().__init__(
            f"内容大小 {size} 超过限制 {max_size}",
            "CONTENT_TOO_LARGE",
        )
        self.size = size
        self.max_size = max_size


class DeliveryError(DispatchError):
    """投递失败（飞书 API 返回错误或无响应）"""

    def __init__(self, message: str):
        super().__init__(message, "DELIVERY_FAILED")


class InvalidMessageTypeError(DispatchError):
    """无效的消息类型"""

    def __init__(self, message_type: str):
        super().__init__(
            f"无效的消息类型: {message_type}",
            "INVALID_MESSAGE_TYPE",
        )
        self.message_type = message_type


class DiscardedByRouteError(DispatchError):
    """消息被路由规则丢弃"""

    def __init__(self, reason: str):
        super().__init__(reason, "DISCARDED_BY_ROUTE")
        self.reason = reason
