"""
RPA Processors Main Entry Point

用于从命令行启动 RPA 桥接器。
"""

import logging

from processors.claude_code import ClaudeRPABridge

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)

if __name__ == "__main__":
    bridge = ClaudeRPABridge()
    try:
        bridge.monitor()
    except KeyboardInterrupt:
        bridge.stop()
