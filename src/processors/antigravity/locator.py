"""Antigravity IDE 窗口定位与消息注入。

直接使用已授权 Python 进程的 macOS API，不再通过 osascript/System Events
子进程，避免权限归属落到 /usr/bin/osascript。
"""

import logging
import subprocess
import time
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


def _load_macos_apis():
    """延迟导入 macOS 专用 API，使非 macOS 测试环境仍可导入模块。"""
    try:
        import AppKit
        import ApplicationServices
        import Quartz

        return AppKit, ApplicationServices, Quartz
    except ImportError as exc:
        logger.error("PyObjC macOS RPA dependencies unavailable: %s", exc)
        return None, None, None


def _find_running_app() -> Optional[Any]:
    AppKit, _, _ = _load_macos_apis()
    if AppKit is None:
        return None

    for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() == "Antigravity":
            return app
    return None


def find_ide_window() -> Dict[str, Any]:
    """确认 Antigravity 主应用正在运行。"""
    app = _find_running_app()
    if not app:
        return {"found": False, "output": "NOT_FOUND"}

    pid = int(app.processIdentifier())
    return {
        "found": True,
        "app": "Antigravity",
        "pid": pid,
        "output": f"FOUND|Antigravity|pid={pid}",
    }


def _copy_ax_attribute(Accessibility, element, attribute, default=None):
    error, value = Accessibility.AXUIElementCopyAttributeValue(element, attribute, None)
    return value if error == Accessibility.kAXErrorSuccess else default


def _find_ax_element(Accessibility, root, predicate, max_nodes: int = 8000):
    """在 AX 树中深度优先查找元素，限制节点数避免异常页面无限遍历。"""
    stack = [root]
    visited = 0
    while stack and visited < max_nodes:
        element = stack.pop()
        visited += 1
        if predicate(element):
            return element
        children = _copy_ax_attribute(
            Accessibility,
            element,
            Accessibility.kAXChildrenAttribute,
            [],
        )
        if children:
            stack.extend(reversed(children))
    return None


def _find_message_controls(Accessibility, pid: int):
    root = Accessibility.AXUIElementCreateApplication(pid)

    input_element = _find_ax_element(
        Accessibility,
        root,
        lambda el: (
            _copy_ax_attribute(Accessibility, el, Accessibility.kAXRoleAttribute)
            == Accessibility.kAXTextAreaRole
            and _copy_ax_attribute(
                Accessibility, el, Accessibility.kAXDescriptionAttribute, ""
            )
            == "Message input"
        ),
    )
    cancel_button = _find_ax_element(
        Accessibility,
        root,
        lambda el: (
            _copy_ax_attribute(Accessibility, el, Accessibility.kAXRoleAttribute)
            == Accessibility.kAXButtonRole
            and (
                "Cancel"
                in _copy_ax_attribute(
                    Accessibility, el, Accessibility.kAXDescriptionAttribute, ""
                )
                or "Stop execution"
                in _copy_ax_attribute(
                    Accessibility, el, Accessibility.kAXDescriptionAttribute, ""
                )
            )
        ),
    )
    return input_element, cancel_button


def _post_key(Quartz, keycode: int, flags: int = 0) -> None:
    down = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
    up = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
    if flags:
        Quartz.CGEventSetFlags(down, flags)
        Quartz.CGEventSetFlags(up, flags)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def get_input_state() -> Tuple[bool, str]:
    """返回 Antigravity 是否处于可接收新消息的空闲状态。

    仅当检测到正在执行任务（存在 Cancel / Stop execution 按钮）时判定为 busy；
    非 busy 状态下直接返回 ready，允许注入流程自动唤醒前台窗口。
    """
    _, Accessibility, _ = _load_macos_apis()
    if Accessibility is None:
        return False, "PyObjC macOS RPA dependencies unavailable"
    if not Accessibility.AXIsProcessTrusted():
        return False, "Python accessibility permission denied"

    app = _find_running_app()
    if not app:
        return False, "Antigravity is not running"

    _, cancel_button = _find_message_controls(
        Accessibility, int(app.processIdentifier())
    )
    if cancel_button is not None:
        return False, "Antigravity is busy"
    return True, "Antigravity is ready"


def activate_and_type(
    text: str, target: Optional[Dict[str, Any]] = None
) -> Tuple[bool, str]:
    """激活 Antigravity，将文本粘贴到消息框并提交。"""
    AppKit, Accessibility, Quartz = _load_macos_apis()
    if AppKit is None or Accessibility is None or Quartz is None:
        return False, "PyObjC macOS RPA dependencies unavailable"
    if not Accessibility.AXIsProcessTrusted():
        return False, "Python accessibility permission denied"

    app = _find_running_app()
    if not app:
        return False, "Antigravity is not running"

    try:
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        time.sleep(0.4)

        input_element, cancel_button = _find_message_controls(
            Accessibility, int(app.processIdentifier())
        )
        if input_element is None:
            return False, "Antigravity message input not found"
        if cancel_button is not None:
            return False, "Antigravity is busy"

        focus_error = Accessibility.AXUIElementSetAttributeValue(
            input_element, Accessibility.kAXFocusedAttribute, True
        )
        if focus_error != Accessibility.kAXErrorSuccess:
            return False, f"Unable to focus Antigravity message input: {focus_error}"

        previous_clipboard = subprocess.run(
            ["pbpaste"], capture_output=True, check=False, timeout=5
        ).stdout
        try:
            subprocess.run(
                ["pbcopy"], input=text.encode("utf-8"), check=True, timeout=5
            )
            command = Quartz.kCGEventFlagMaskCommand
            _post_key(Quartz, 37, command)  # Command-L 聚焦输入框
            time.sleep(0.05)
            _post_key(Quartz, 0, command)  # Command-A
            time.sleep(0.05)
            _post_key(Quartz, 9, command)  # Command-V

            # 轮询验证输入框中的内容是否已经匹配（最多等待 1.5s，每 0.1s 检查一次）
            inserted = ""
            for _ in range(15):
                time.sleep(0.1)
                inserted = _copy_ax_attribute(
                    Accessibility,
                    input_element,
                    Accessibility.kAXValueAttribute,
                    "",
                )
                if inserted and inserted.strip() == text.strip():
                    break
        finally:
            # 确认注入完成或超时后再安全恢复剪贴板
            subprocess.run(["pbcopy"], input=previous_clipboard, check=False, timeout=5)

        if not inserted or inserted.strip() != text.strip():
            logger.warning(
                "Antigravity message input verification failed: expected=%r, actual=%r",
                text[:60],
                (inserted or "")[:60],
            )
            return False, "Antigravity message input verification failed"

        # 发送 Return 键 (macOS kVK_Return = 36 / 0x24) 提交消息
        _post_key(Quartz, 36)
        return True, "Message sent to Antigravity"
    except Exception as exc:
        logger.error("Antigravity injection failed: %s", exc, exc_info=True)
        return False, f"Antigravity injection failed: {exc}"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(find_ide_window())
