#!/usr/bin/env python3
"""
Claude Code RPA 桥接器

继承 BaseRPABridge，实现 Claude Code CLI 特有逻辑：
- Terminal/iTerm2 窗口检测
- AppleScript 粘贴注入
- 远程授权确认
- Session 捕获与绑定
"""

import sys
from pathlib import Path

# 添加项目根目录到 Python 路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .__main__ import ClaudeRPABridge

__all__ = ["ClaudeRPABridge"]
