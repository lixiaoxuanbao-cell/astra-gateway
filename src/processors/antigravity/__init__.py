#!/usr/bin/env python3
"""
Antigravity IDE RPA 桥接器

从 astra_gateway PostgreSQL 数据库消费消息，
通过 AppleScript 注入到 Antigravity IDE。
"""

from .__main__ import AntigravityRPABridge

__all__ = ["AntigravityRPABridge"]
