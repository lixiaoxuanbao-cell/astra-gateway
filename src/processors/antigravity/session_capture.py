#!/usr/bin/env python3
"""
Antigravity IDE Session Capture

Antigravity IDE 不支持类似 Claude Code 的 session 捕获。
此模块提供空实现，保持接口一致性。
"""

import logging
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


class AntigravitySessionCapture:
    """Antigravity IDE Session 捕获器（空实现）"""

    def capture_active_session(self) -> Optional[Tuple[str, int]]:
        """捕获当前活跃会话（Antigravity 不支持）

        Returns:
            None: Antigravity IDE 不支持 session 捕获
        """
        logger.debug("Antigravity IDE does not support session capture")
        return None
