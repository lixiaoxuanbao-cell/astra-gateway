"""
结构化日志配置模块 (TD-20)

提供 structlog + 标准 logging 的统一配置。
- 生产环境: JSON 格式输出
- 开发环境: 彩色 Console 格式输出

structlog 与标准 logging 完全兼容，未迁移的模块继续使用
logging.getLogger() 也会自动获得结构化格式。

使用示例:
    from src.core.logging_config import get_logger

    logger = get_logger(__name__)
    logger.info("消息已发送", bot_id="astra", message_type="card")
"""

import logging
import os
import sys
from typing import Any, Dict, List, Optional

import structlog


def _add_app_context(
    logger: Any, method_name: str, event_dict: Dict[str, Any]
) -> Dict[str, Any]:
    """添加应用级上下文字段（缺省值）。

    仅在 event_dict 中尚未绑定时填充默认值，
    调用方通过 logger.bind() 或关键字参数覆盖。
    """
    event_dict.setdefault("request_id", None)
    event_dict.setdefault("consumer_id", None)
    event_dict.setdefault("bot_id", None)
    return event_dict


def configure_logging(
    *,
    level: Optional[str] = None,
    force_json: bool = False,
) -> None:
    """初始化 structlog + 标准 logging。

    参数:
        level: 日志级别，默认从 LOG_LEVEL 环境变量读取，兜底 INFO。
        force_json: 强制使用 JSON 格式（忽略 ENVIRONMENT 判断）。
    """
    env = os.getenv("ENVIRONMENT", "development").lower()
    use_json = force_json or env in ("production", "staging")
    log_level = getattr(
        logging, (level or os.getenv("LOG_LEVEL", "INFO")).upper(), logging.INFO
    )

    # --- 共享处理器链 ---
    shared_processors: List[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.ExtraAdder(),
        _add_app_context,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]

    if use_json:
        renderer: structlog.types.Processor = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    # --- 标准 logging 配置 ---
    # 让标准 logging 的输出也经过 structlog 格式化
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=log_level,
        force=True,
    )

    # 为标准 logging 设置 structlog 格式化处理器
    stdlib_processors: List[structlog.types.Processor] = [
        structlog.stdlib.ProcessorFormatter.remove_processors_meta,
        renderer,
    ]

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=stdlib_processors,
        foreign_pre_chain=shared_processors,
    )

    # 替换 root handler 的 formatter
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.setFormatter(formatter)

    # --- structlog 配置 ---
    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """获取结构化 logger。

    参数:
        name: logger 名称，通常传 __name__。

    返回:
        绑定了应用上下文的 structlog BoundLogger。
    """
    return structlog.get_logger(name)
