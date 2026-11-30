#!/usr/bin/env python3
"""
Antigravity IDE RPA 桥接器

从 astra_gateway PostgreSQL 数据库消费消息，
通过已授权的 Python 3.11 原生 macOS 事件注入到 Antigravity IDE。
"""

import logging
import sys
from pathlib import Path

# 添加项目根目录到 Python 路径，并在导入模型前加载项目环境。
# crypto.py 会在导入时校验 ENCRYPTION_KEY，必须先读取 .env。
_project_root = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(_project_root))

import dotenv

dotenv.load_dotenv(_project_root / ".env", override=False)

from src.processors.antigravity.locator import (
    activate_and_type,
    find_ide_window,
    get_input_state,
)
from src.processors.base_rpa import BaseRPABridge

# Setup logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("antigravity_rpa")


class AntigravityRPABridge(BaseRPABridge):
    """Antigravity IDE RPA 桥接器"""

    def __init__(self, consumer_id=None, bot_names=None):
        if consumer_id is None:
            consumer_id = "antigravity"
        super().__init__(
            name="antigravity_ide",
            poll_interval=5,
            consumer_id=consumer_id,  # 优先使用 consumer_id
            bot_names=bot_names,  # 向后兼容
        )
        logger.info("Antigravity IDE RPA Bridge initialized")

    # --- 抽象方法实现 ---

    def find_target_window(self, **kwargs) -> dict:
        """查找 Antigravity IDE 窗口"""
        return find_ide_window()

    def inject_text(self, text: str, **kwargs) -> tuple[bool, str]:
        """激活 Antigravity 窗口并注入文本。"""
        return activate_and_type(text)

    def process_message(self, message: dict) -> bool:
        """Antigravity 忙碌时保留 pending，不消耗消息重试次数。"""
        ready, reason = get_input_state()
        if not ready:
            logger.info(
                "Antigravity unavailable; deferring message %s: %s",
                message.get("message_id"),
                reason,
            )
            return False
        return super().process_message(message)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Antigravity IDE RPA Bridge")
    parser.add_argument(
        "--bot-names",
        nargs="+",
        default=["ops"],
        help="Bot IDs to consume messages from",
    )
    args = parser.parse_args()

    bridge = AntigravityRPABridge(bot_names=args.bot_names)

    try:
        bridge.monitor()
    except KeyboardInterrupt:
        logger.info("Shutting down Antigravity IDE RPA Bridge...")
        bridge.stop()
