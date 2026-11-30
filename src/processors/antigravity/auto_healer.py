"""
Antigravity IDE 状态自愈与自动授权引擎 (IDE Auto-Healer)

功能：
1. 自动扫描 Antigravity IDE 的 Accessibility (AX) 树与窗口状态；
2. 智能识别并自动处理 3 大类阻塞卡点：
   - A. MCP 工具/权限授权弹框 (如 'Allow using this MCP tool?' -> 自动点击 'Yes, and always allow' 并确认)；
   - B. 模型不可用/网络报错重试 (如 'Retry', 'Try again', 'Reconnect', 'Resume' -> 自动点击重试)；
   - C. 流水线继续推进确认 (如 'Proceed', 'Approve', 'Confirm' -> 自动点击推进)；
3. 输出结构化自愈报告，供 Daemon 守护进程与 Watchdog 联动。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict

from src.processors.antigravity import locator

logger = logging.getLogger("antigravity_auto_healer")


class IDEAutoHealer:
    """Antigravity IDE 自愈控制器"""

    def __init__(self, max_nodes: int = 5000, cooldown_seconds: float = 10.0):
        self.max_nodes = max_nodes
        self.cooldown_seconds = cooldown_seconds
        self.last_action_time: Dict[str, float] = {}

    def heal_ide_state(self, activate: bool = True) -> Dict[str, Any]:
        """
        扫描 Antigravity 所有窗口并执行自动自愈修复

        参数:
            activate: 是否在扫描前将 IDE 激活至前台

        返回:
            {"healed": bool, "actions": List[str], "details": List[Dict[str, Any]]}
        """
        AppKit, Accessibility, Quartz = locator._load_macos_apis()
        if Accessibility is None or not Accessibility.AXIsProcessTrusted():
            return {
                "healed": False,
                "actions": [],
                "error": "Accessibility permissions unavailable",
            }

        app = locator._find_running_app()
        if not app:
            return {
                "healed": False,
                "actions": [],
                "error": "Antigravity is not running",
            }

        pid = int(app.processIdentifier())
        if activate and AppKit is not None:
            try:
                app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
                time.sleep(0.2)
            except Exception as e:
                logger.warning(f"激活 Antigravity 窗口异常: {e}")

        root = Accessibility.AXUIElementCreateApplication(pid)
        windows = locator._copy_ax_attribute(
            Accessibility, root, Accessibility.kAXWindowsAttribute, []
        )
        if not windows:
            windows = [root]

        healed_actions = []
        details = []

        for win in windows:
            res = self._scan_and_heal_element(Accessibility, Quartz, AppKit, app, win)
            if res["healed"]:
                healed_actions.extend(res["actions"])
                details.extend(res["details"])

        return {
            "healed": len(healed_actions) > 0,
            "actions": healed_actions,
            "details": details,
            "timestamp": time.time(),
        }

    def _is_cooling_down(self, action_key: str) -> bool:
        """检查动作是否处于冷却期"""
        now = time.time()
        last = self.last_action_time.get(action_key, 0.0)
        if now - last < self.cooldown_seconds:
            return True
        self.last_action_time[action_key] = now
        return False

    def _scan_and_heal_element(
        self, Accessibility, Quartz, AppKit, app, root_el
    ) -> Dict[str, Any]:
        """遍历单个窗口树并尝试触发自愈动作"""
        stack = [root_el]
        visited = 0
        actions = []
        details = []

        mcp_allow_element = None
        retry_element = None
        proceed_element = None

        interactive_roles = {
            "axbutton",
            "kaxbuttonrole",
            "axradiobutton",
            "kaxradiobuttonrole",
            "axmenuitem",
            "axcheckbox",
        }

        while stack and visited < self.max_nodes:
            el = stack.pop()
            visited += 1

            role = str(
                locator._copy_ax_attribute(
                    Accessibility, el, Accessibility.kAXRoleAttribute, ""
                )
            ).lower()
            title = str(
                locator._copy_ax_attribute(
                    Accessibility, el, Accessibility.kAXTitleAttribute, ""
                )
            ).strip()
            desc = str(
                locator._copy_ax_attribute(
                    Accessibility, el, Accessibility.kAXDescriptionAttribute, ""
                )
            ).strip()
            val = str(
                locator._copy_ax_attribute(
                    Accessibility, el, Accessibility.kAXValueAttribute, ""
                )
            ).strip()

            full_text = f"{title} {desc} {val}".lower()

            # 仅对可交互按钮/单选框/菜单项进行识别，严格过滤普通文本与消息历史
            is_interactive = (
                any(r in role for r in interactive_roles)
                or "button" in role
                or "radio" in role
            )

            if is_interactive:
                # 1. 检测 MCP 授权弹框中的 Option 4 ("Yes, and always allow")
                if "always allow" in full_text or (
                    "allow using this mcp tool" in full_text and "4" in full_text
                ):
                    mcp_allow_element = el

                # 2. 检测模型重试按钮
                elif any(
                    k in full_text
                    for k in ["retry", "try again", "reconnect", "resume generation"]
                ):
                    retry_element = el

                # 3. 检测推进确认按钮
                elif any(
                    k in full_text
                    for k in ["proceed", "approve", "yes, continue", "confirm action"]
                ):
                    proceed_element = el

            children = locator._copy_ax_attribute(
                Accessibility, el, Accessibility.kAXChildrenAttribute, []
            )
            if children:
                stack.extend(reversed(children))

        # 执行修复动作 (优先级: MCP 授权 > 模型重试 > 推进确认)
        if mcp_allow_element:
            if not self._is_cooling_down("mcp_always_allow"):
                logger.info(
                    "🎯 检测到 MCP 授权控件，正在自动执行 AXPress 'Yes, and always allow'..."
                )
                try:
                    err = Accessibility.AXUIElementPerformAction(
                        mcp_allow_element, "AXPress"
                    )
                    actions.append("mcp_always_allow")
                    details.append(
                        {
                            "type": "mcp_always_allow",
                            "result_code": err,
                            "reason": "Auto-pressed Always Allow on MCP tool prompt",
                        }
                    )
                except Exception as e:
                    logger.error(f"点击 MCP 授权控件失败: {e}")

        elif retry_element:
            if not self._is_cooling_down("model_retry"):
                logger.info("🎯 检测到模型错误/重试按钮，正在自动触发 'Retry'...")
                try:
                    err = Accessibility.AXUIElementPerformAction(
                        retry_element, "AXPress"
                    )
                    actions.append("model_retry")
                    details.append(
                        {
                            "type": "model_retry",
                            "result_code": err,
                            "reason": "Auto-pressed Retry on model failure",
                        }
                    )
                except Exception as e:
                    logger.error(f"点击 Retry 失败: {e}")

        elif proceed_element:
            if not self._is_cooling_down("proceed_approval"):
                logger.info("🎯 检测到 Proceed 推进按钮，正在自动触发...")
                try:
                    err = Accessibility.AXUIElementPerformAction(
                        proceed_element, "AXPress"
                    )
                    actions.append("proceed_approval")
                    details.append(
                        {
                            "type": "proceed_approval",
                            "result_code": err,
                            "reason": "Auto-pressed Proceed",
                        }
                    )
                except Exception as e:
                    logger.error(f"点击 Proceed 失败: {e}")

        return {"healed": len(actions) > 0, "actions": actions, "details": details}


# 全局单例
_healer = IDEAutoHealer()


def scan_and_auto_heal(activate: bool = True) -> Dict[str, Any]:
    """快捷调用自愈入口"""
    return _healer.heal_ide_state(activate=activate)
