"""
可复用的重试装饰器

提供指数退避重试机制，封装为通用装饰器。
"""

import logging
import time
from functools import wraps
from typing import Tuple

logger = logging.getLogger(__name__)

# 飞书 API 可重试的错误码（token 过期等临时性错误）
RETRYABLE_CODES = (40001, 40011)


def retry(
    max_attempts: int = 3,
    backoff_base: int = 2,
    retryable_codes: Tuple[int, ...] = RETRYABLE_CODES,
):
    """
    指数退避重试装饰器

    参数：
        max_attempts: 最大重试次数
        backoff_base: 退避基数（秒）
        retryable_codes: 可重试的飞书 API 错误码
    """

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_attempts):
                try:
                    result = func(*args, **kwargs)

                    # 检查飞书 API 响应中的错误码
                    if hasattr(result, "code") and result.code in retryable_codes:
                        wait = backoff_base**attempt
                        logger.warning(
                            f"[retry] {func.__name__} 返回可重试错误码 {result.code}，"
                            f"{wait}s 后重试 ({attempt + 1}/{max_attempts})"
                        )
                        time.sleep(wait)
                        continue

                    return result

                except Exception as e:
                    last_exception = e
                    if attempt < max_attempts - 1:
                        wait = backoff_base**attempt
                        logger.warning(
                            f"[retry] {func.__name__} 异常: {e}，"
                            f"{wait}s 后重试 ({attempt + 1}/{max_attempts})"
                        )
                        time.sleep(wait)
                    else:
                        logger.error(
                            f"[retry] {func.__name__} 重试 {max_attempts} 次后仍失败: {e}"
                        )
                        # 通知实例级错误恢复（如果存在）
                        if args and hasattr(args[0], "_handle_api_error"):
                            args[0]._handle_api_error(e, func.__name__)
                        raise

            # 所有重试用尽但未抛异常（API 错误码场景）
            if last_exception:
                raise last_exception
            return result

        return wrapper

    return decorator
