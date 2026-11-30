"""Antigravity RPA 窗口定位与注入测试。"""

from unittest import mock

from src.processors.antigravity import locator


def _running_app(pid=1234):
    app = mock.MagicMock()
    app.localizedName.return_value = "Antigravity"
    app.processIdentifier.return_value = pid
    return app


def test_find_ide_window_returns_running_antigravity():
    app = _running_app()

    with mock.patch.object(locator, "_find_running_app", return_value=app):
        result = locator.find_ide_window()

    assert result == {
        "found": True,
        "app": "Antigravity",
        "pid": 1234,
        "output": "FOUND|Antigravity|pid=1234",
    }


def test_activate_and_type_stops_when_accessibility_is_denied():
    appkit = mock.MagicMock()
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = False

    with (
        mock.patch.object(
            locator,
            "_load_macos_apis",
            return_value=(appkit, accessibility, quartz),
        ),
        mock.patch.object(locator, "_find_running_app") as find_app,
    ):
        success, detail = locator.activate_and_type("hello")

    assert success is False
    assert detail == "Python accessibility permission denied"
    find_app.assert_not_called()


def test_activate_and_type_injects_once_when_authorized():
    appkit = mock.MagicMock()
    appkit.NSApplicationActivateIgnoringOtherApps = 1
    accessibility = mock.MagicMock()
    quartz = mock.MagicMock()
    quartz.kCGEventFlagMaskCommand = 0x100000
    accessibility.AXIsProcessTrusted.return_value = True
    accessibility.kAXErrorSuccess = 0
    accessibility.kAXFocusedAttribute = "AXFocused"
    accessibility.kAXValueAttribute = "AXValue"
    accessibility.AXUIElementSetAttributeValue.return_value = 0
    app = _running_app()
    input_element = mock.sentinel.input_element

    with (
        mock.patch.object(
            locator,
            "_load_macos_apis",
            return_value=(appkit, accessibility, quartz),
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(locator.time, "sleep"),
        mock.patch.object(locator.subprocess, "run") as run,
        mock.patch.object(locator, "_post_key") as post_key,
        mock.patch.object(
            locator,
            "_find_message_controls",
            return_value=(input_element, None),
        ),
        mock.patch.object(locator, "_copy_ax_attribute", return_value="hello"),
    ):
        success, detail = locator.activate_and_type("hello")

    assert success is True
    assert detail == "Message sent to Antigravity"
    app.activateWithOptions_.assert_called_once_with(1)
    accessibility.AXUIElementSetAttributeValue.assert_called_once_with(
        input_element, "AXFocused", True
    )
    assert run.call_args_list == [
        mock.call(["pbpaste"], capture_output=True, check=False, timeout=5),
        mock.call(["pbcopy"], input=b"hello", check=True, timeout=5),
        mock.call(["pbcopy"], input=run.return_value.stdout, check=False, timeout=5),
    ]
    assert post_key.call_args_list == [
        mock.call(quartz, 37, quartz.kCGEventFlagMaskCommand),
        mock.call(quartz, 0, quartz.kCGEventFlagMaskCommand),
        mock.call(quartz, 9, quartz.kCGEventFlagMaskCommand),
        mock.call(quartz, 36),
    ]


def test_get_input_state_reports_busy_with_cancel_button():
    accessibility = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    app = _running_app()

    with (
        mock.patch.object(
            locator,
            "_load_macos_apis",
            return_value=(mock.MagicMock(), accessibility, mock.MagicMock()),
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(
            locator,
            "_find_message_controls",
            return_value=(mock.sentinel.input_element, mock.sentinel.cancel_button),
        ),
    ):
        ready, detail = locator.get_input_state()

    assert ready is False
    assert detail == "Antigravity is busy"


def test_get_input_state_reports_ready_when_idle():
    accessibility = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    app = _running_app()

    with (
        mock.patch.object(
            locator,
            "_load_macos_apis",
            return_value=(mock.MagicMock(), accessibility, mock.MagicMock()),
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(
            locator,
            "_find_message_controls",
            return_value=(mock.sentinel.input_element, None),
        ),
    ):
        ready, detail = locator.get_input_state()

    assert ready is True
    assert detail == "Antigravity is ready"


def test_get_input_state_reports_ready_when_input_element_is_none_in_background():
    accessibility = mock.MagicMock()
    accessibility.AXIsProcessTrusted.return_value = True
    app = _running_app()

    with (
        mock.patch.object(
            locator,
            "_load_macos_apis",
            return_value=(mock.MagicMock(), accessibility, mock.MagicMock()),
        ),
        mock.patch.object(locator, "_find_running_app", return_value=app),
        mock.patch.object(
            locator,
            "_find_message_controls",
            return_value=(None, None),
        ),
    ):
        ready, detail = locator.get_input_state()

    assert ready is True
    assert detail == "Antigravity is ready"
