"""Antigravity IDE 状态自愈与自动授权单元测试。"""

from unittest import mock

from src.processors.antigravity import auto_healer, locator


def _running_app(pid=1234):
    app = mock.MagicMock()
    app.localizedName.return_value = "Antigravity"
    app.processIdentifier.return_value = pid
    return app


def test_heal_ide_state_fails_when_accessibility_not_trusted():
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = False

    with mock.patch.object(
        locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
    ):
        healer = auto_healer.IDEAutoHealer()
        res = healer.heal_ide_state(activate=False)

    assert res["healed"] is False
    assert res["actions"] == []
    assert res["error"] == "Accessibility permissions unavailable"


def test_heal_ide_state_fails_when_app_not_running():
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True

    with (
        mock.patch.object(
            locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
        ),
        mock.patch.object(locator, "_find_running_app", return_value=None),
    ):
        healer = auto_healer.IDEAutoHealer()
        res = healer.heal_ide_state(activate=False)

    assert res["healed"] is False
    assert res["actions"] == []
    assert res["error"] == "Antigravity is not running"


def test_heal_ide_state_handles_mcp_allow_prompt():
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    accessibility.kAXWindowsAttribute = "AXWindows"
    accessibility.kAXRoleAttribute = "AXRole"
    accessibility.kAXTitleAttribute = "AXTitle"
    accessibility.kAXDescriptionAttribute = "AXDescription"
    accessibility.kAXValueAttribute = "AXValue"
    accessibility.kAXChildrenAttribute = "AXChildren"

    app = _running_app()
    root_win = mock.MagicMock()
    mcp_dialog_el = mock.MagicMock()

    def fake_copy_attr(acc, el, attr, default=None):
        if attr == "AXWindows":
            return [root_win]
        if attr == "AXChildren":
            if el == root_win:
                return [mcp_dialog_el]
            return []
        if attr == "AXTitle":
            if el == mcp_dialog_el:
                return "4. Yes, and always allow"
            return ""
        if attr == "AXDescription":
            if el == mcp_dialog_el:
                return "Allow using this MCP tool?"
            return ""
        if attr == "AXRole":
            return "AXRadioButton"
        return default

    with (
        mock.patch.object(
            locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(locator, "_copy_ax_attribute", side_effect=fake_copy_attr),
    ):
        healer = auto_healer.IDEAutoHealer()
        res = healer.heal_ide_state(activate=False)

    assert res["healed"] is True
    assert "mcp_always_allow" in res["actions"]
    accessibility.AXUIElementPerformAction.assert_called_with(mcp_dialog_el, "AXPress")


def test_heal_ide_state_ignores_non_interactive_text():
    """验证普通聊天记录中的文本不会被误判为弹框"""
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    accessibility.kAXWindowsAttribute = "AXWindows"
    accessibility.kAXRoleAttribute = "AXRole"
    accessibility.kAXTitleAttribute = "AXTitle"
    accessibility.kAXDescriptionAttribute = "AXDescription"
    accessibility.kAXValueAttribute = "AXValue"
    accessibility.kAXChildrenAttribute = "AXChildren"

    app = _running_app()
    root_win = mock.MagicMock()
    chat_text_el = mock.MagicMock()

    def fake_copy_attr(acc, el, attr, default=None):
        if attr == "AXWindows":
            return [root_win]
        if attr == "AXChildren":
            if el == root_win:
                return [chat_text_el]
            return []
        if attr == "AXTitle":
            if el == chat_text_el:
                return "4. Yes, and always allow"
            return ""
        if attr == "AXDescription":
            if el == chat_text_el:
                return "This is chat history with always allow"
            return ""
        if attr == "AXRole":
            return "AXStaticText"  # 纯文本，非交互控件
        return default

    with (
        mock.patch.object(
            locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(locator, "_copy_ax_attribute", side_effect=fake_copy_attr),
    ):
        healer = auto_healer.IDEAutoHealer()
        res = healer.heal_ide_state(activate=False)

    # 应当被过滤，不触发自愈
    assert res["healed"] is False
    assert res["actions"] == []


def test_heal_ide_state_handles_retry_button():
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    accessibility.kAXWindowsAttribute = "AXWindows"
    accessibility.kAXRoleAttribute = "AXRole"
    accessibility.kAXTitleAttribute = "AXTitle"
    accessibility.kAXDescriptionAttribute = "AXDescription"
    accessibility.kAXValueAttribute = "AXValue"
    accessibility.kAXChildrenAttribute = "AXChildren"

    app = _running_app()
    root_win = mock.MagicMock()
    retry_btn = mock.MagicMock()

    def fake_copy_attr(acc, el, attr, default=None):
        if attr == "AXWindows":
            return [root_win]
        if attr == "AXChildren":
            if el == root_win:
                return [retry_btn]
            return []
        if attr == "AXTitle":
            if el == retry_btn:
                return "Retry"
            return ""
        if attr == "AXRole":
            return "AXButton"
        return default

    with (
        mock.patch.object(
            locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(locator, "_copy_ax_attribute", side_effect=fake_copy_attr),
    ):
        healer = auto_healer.IDEAutoHealer()
        res = healer.heal_ide_state(activate=False)

    assert res["healed"] is True
    assert "model_retry" in res["actions"]
    accessibility.AXUIElementPerformAction.assert_called_with(retry_btn, "AXPress")


def test_heal_ide_state_handles_proceed_button():
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    accessibility.kAXWindowsAttribute = "AXWindows"
    accessibility.kAXRoleAttribute = "AXRole"
    accessibility.kAXTitleAttribute = "AXTitle"
    accessibility.kAXDescriptionAttribute = "AXDescription"
    accessibility.kAXValueAttribute = "AXValue"
    accessibility.kAXChildrenAttribute = "AXChildren"

    app = _running_app()
    root_win = mock.MagicMock()
    proceed_btn = mock.MagicMock()

    def fake_copy_attr(acc, el, attr, default=None):
        if attr == "AXWindows":
            return [root_win]
        if attr == "AXChildren":
            if el == root_win:
                return [proceed_btn]
            return []
        if attr == "AXTitle":
            if el == proceed_btn:
                return "Proceed"
            return ""
        if attr == "AXRole":
            return "AXButton"
        return default

    with (
        mock.patch.object(
            locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(locator, "_copy_ax_attribute", side_effect=fake_copy_attr),
    ):
        healer = auto_healer.IDEAutoHealer()
        res = healer.heal_ide_state(activate=False)

    assert res["healed"] is True
    assert "proceed_approval" in res["actions"]
    accessibility.AXUIElementPerformAction.assert_called_with(proceed_btn, "AXPress")


def test_heal_ide_state_cooldown():
    """验证 10 秒冷却期内不重复触发"""
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    accessibility.kAXWindowsAttribute = "AXWindows"
    accessibility.kAXRoleAttribute = "AXRole"
    accessibility.kAXTitleAttribute = "AXTitle"
    accessibility.kAXDescriptionAttribute = "AXDescription"
    accessibility.kAXValueAttribute = "AXValue"
    accessibility.kAXChildrenAttribute = "AXChildren"

    app = _running_app()
    root_win = mock.MagicMock()
    proceed_btn = mock.MagicMock()

    def fake_copy_attr(acc, el, attr, default=None):
        if attr == "AXWindows":
            return [root_win]
        if attr == "AXChildren":
            if el == root_win:
                return [proceed_btn]
            return []
        if attr == "AXTitle":
            if el == proceed_btn:
                return "Proceed"
            return ""
        if attr == "AXRole":
            return "AXButton"
        return default

    with (
        mock.patch.object(
            locator, "_load_macos_apis", return_value=(appkit, accessibility, quartz)
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(locator, "_copy_ax_attribute", side_effect=fake_copy_attr),
    ):
        healer = auto_healer.IDEAutoHealer(cooldown_seconds=10.0)
        res1 = healer.heal_ide_state(activate=False)
        assert res1["healed"] is True

        # 立即再次执行，应处于冷却中
        res2 = healer.heal_ide_state(activate=False)
        assert res2["healed"] is False
