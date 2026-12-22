"""Exercise optional picture controls on a simulated, verified Android TV."""

from dataclasses import replace
import unittest

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.picture_extras import (
    MODES, _OPEN, _TREE, mode_options, set_filter, set_mode, set_temporary_backlight,
)
from custom_components.tcl_picture_lab.protocol import DisplayError, SETTINGS, UnsupportedFirmware
from custom_components.tcl_picture_lab.source_probe import (
    INPUT_PROPERTY, POWER_COMMAND, PictureObservation, SourceObservation, SourceProbe,
)
from test_protocol import FakeShell, parcel


SCREEN = """mWakefulness=Awake
mWakefulnessChanging=false
Display Power Controllers: size=1
mScreenState=ON
mScreenReady=true"""


def node(label, attributes="", children=""):
    return (
        f'<node text="{label}" package="com.android.tv.settings" enabled="true" '
        f'{attributes}>{children}</node>'
    )


def menu(row, window="picture:abc123:0"):
    return f'{SCREEN}\n__TCL_VIEW__\n{window}\n<hierarchy rotation="0">{row}</hierarchy>'


def panel(code):
    heading = node("Pré-definição de imagens", 'resource-id="android:id/title" selected="true"')
    value = node(MODES[code], 'resource-id="com.android.tv.settings:id/tv_element_switch_text" selected="true"')
    return menu(node("", 'focusable="true" clickable="true" focused="true" selected="true"', heading + value))


def carousel(code, visible):
    heading = node("Pré-definição de imagens", 'resource-id="com.android.tv.settings:id/operate_option_title"')
    rows = []
    for item in visible:
        attrs = 'focusable="true" resource-id=""'
        if item == code:
            attrs += ' focused="true" selected="true"'
        rows.append(node(MODES[item], attrs))
    return menu(heading + "".join(rows))


class ExtrasTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tv = FakeShell()
        self.tv.values.update(picture_mode=0, blue_light_filter=0)
        self.expected = PictureObservation(SourceObservation("HW15", "HDMI1", "unknown"), 0)
        self.raw = "HW15"
        self.signal = "unknown"
        self.screen = SCREEN
        self.menus = [panel(0), carousel(0, (0, 5))]
        self.transitions = [5]
        self.writes = []
        self.events = []
        self.keep_mode = False
        self.mode_opened = False
        self.dismissals = []
        self.after_write = None
        self.before_write = None

        async def signal_provider(source, raw):
            return self.signal

        self.probe = SourceProbe(self.shell, {"HW15": "HDMI1", "HW16": "HDMI2"}, signal_provider)

    async def shell(self, command):
        if "TCL_MENU_CLOSED" in command:
            self.dismissals.append(command)
            return "TCL_MENU_CLOSED"
        if command == POWER_COMMAND:
            return self.screen
        if command == INPUT_PROPERTY:
            return self.raw
        if command == _OPEN:
            self.mode_opened = True
            return "Status: ok"
        if command == _TREE:
            self.assertTrue(self.mode_opened)
            return self.menus.pop(0)
        if " && input " in command:
            self.assertTrue(self.mode_opened)
            self.assertIn("picture:abc123:0", command)
            self.assertIn("getprop sys.tcl.inputid", command)
            self.assertIn("sha256sum", command)
            self.assertIn("uiautomator dump", command)
            self.assertIn("'HW15'", command)
            self.assertNotIn("input tap", command)
            self.events.append(command.split(" && input keyevent KEYCODE_DPAD_")[1].split(" && ")[0])
            if not self.keep_mode and self.events[-1] != "CENTER":
                self.tv.values["picture_mode"] = self.transitions.pop(0)
            return parcel(self.tv.values["picture_mode"])
        if command.startswith("service call tcl_tv_display 108 "):
            self.writes.append(command)
            if not self.tv.ignore_next_set and self.tv.setter_result == 1:
                self.tv.values["blue_light_filter"] = int(command.split()[7])
            result = parcel(self.tv.setter_result)
        else:
            result = await self.tv(command)
            if command == "service call tcl_tv_display 27" and self.before_write:
                self.before_write()
            if command.startswith("service call tcl_tv_display 100 "):
                self.writes.append(command)
        if self.after_write and self.writes:
            self.after_write()
        return result

    async def test_temporary_backlight_only_changes_current_mode_without_save(self):
        current = replace(self.expected, picture_mode=51)
        self.tv.values["picture_mode"] = 51
        self.assertEqual(await set_temporary_backlight(self.shell, self.probe, current, 39), 39)
        await set_temporary_backlight(self.shell, self.probe, current, 39)
        self.assertEqual(self.writes, ["service call tcl_tv_display 100 i32 0 i32 39 i32 0"])
        self.assertEqual(SETTINGS["backlight"].setter_suffix, (2,))

    async def test_filter_confirmed_noop_and_disabled(self):
        self.assertIs(await set_filter(self.shell, self.probe, self.expected, True), True)
        await set_filter(self.shell, self.probe, self.expected, True)
        self.assertIs(await set_filter(self.shell, self.probe, self.expected, False), False)
        self.assertEqual(self.writes, [
            "service call tcl_tv_display 108 i32 0 i32 1 i32 2",
            "service call tcl_tv_display 108 i32 0 i32 0 i32 2",
        ])
        self.assertFalse(SETTINGS["blue_light_filter"].writable)

    async def test_invalid_requests_never_touch_binder(self):
        for action, invalid in (
            (set_temporary_backlight, (-1, 101, True, "50", 3.5)),
            (set_filter, (1, 0, "false", None)),
            (set_mode, (False, 51, -1, 61, "5", 5.0)),
        ):
            for value in invalid:
                with self.subTest(value=value), self.assertRaises((ValueError, DisplayError)):
                    await action(self.shell, self.probe, self.expected, value)
        self.assertFalse(self.tv.commands or self.writes or self.mode_opened)

    async def test_requires_matching_firmware(self):
        self.tv.sha = "f" * 64
        for action, value in ((set_filter, True), (set_mode, 5), (set_temporary_backlight, 33)):
            with self.assertRaises(UnsupportedFirmware):
                await action(self.shell, self.probe, self.expected, value)
        self.assertFalse(any("service call" in command for command in self.tv.commands))
        self.assertFalse(self.mode_opened)

    async def test_stale_mode_unknown_input_and_screen_off_block_every_adjustment(self):
        missing = replace(self.expected, input=SourceObservation(None, "unknown", "unknown"))
        stale = replace(self.expected, picture_mode=1)
        for action, value in ((set_filter, True), (set_mode, 5), (set_temporary_backlight, 33)):
            with self.assertRaises(ContextError):
                await action(self.shell, self.probe, missing, value)
            with self.assertRaises((ContextError, DisplayError)):
                await action(self.shell, self.probe, stale, value)
            self.screen = SCREEN.replace("=ON", "=OFF")
            with self.assertRaises(ContextError):
                await action(self.shell, self.probe, self.expected, value)
            self.screen = SCREEN
        self.assertFalse(self.writes or self.mode_opened)

    async def test_source_changed_before_write(self):
        self.before_write = lambda: setattr(self, "raw", "HW16")
        with self.assertRaises(ContextError):
            await set_filter(self.shell, self.probe, self.expected, True)
        self.assertFalse(self.writes)

    async def test_signal_changed_after_write_never_rolls_back(self):
        self.after_write = lambda: setattr(self, "signal", "hdr10")
        with self.assertRaises(ContextError):
            await set_temporary_backlight(self.shell, self.probe, self.expected, 30)
        self.assertEqual(len(self.writes), 1)

    async def test_unconfirmed_write_does_not_report_success(self):
        self.tv.ignore_next_set = True
        with self.assertRaises(DisplayError):
            await set_filter(self.shell, self.probe, self.expected, True)
        self.tv.setter_result = 0
        with self.assertRaises(DisplayError):
            await set_temporary_backlight(self.shell, self.probe, self.expected, 28)

    async def test_mode_changes_only_through_the_verified_menu(self):
        self.assertEqual(set(mode_options(0)), {0, 1, 2, 3, 4, 5, 60})
        self.assertEqual(mode_options(51), {51: "Dolby Visão IQ", 46: "Filme brilhante", 47: "Filme escuro"})
        self.assertEqual(mode_options(39), {})
        self.assertEqual(mode_options(True), {})
        self.assertEqual(await set_mode(self.shell, self.probe, self.expected, 0), 0)
        self.assertFalse(self.mode_opened)
        self.assertEqual(await set_mode(self.shell, self.probe, self.expected, 5), 5)
        self.assertEqual(self.events, ["CENTER", "RIGHT"])
        self.assertEqual(len(self.dismissals), 1)
        self.assertIn("owned:abc123)", self.dismissals[0])
        self.assertFalse(any(command.startswith("service call tcl_tv_display 26 ") for command in self.tv.commands))

    async def test_dolby_carousel_applies_each_arrow_without_a_final_center(self):
        visible = (51, 46, 47)
        for start, end, key in ((51, 47, "RIGHT"), (47, 51, "LEFT")):
            self.tv.values["picture_mode"] = start
            self.transitions = [46, end]
            self.events = []
            self.menus = [panel(start), carousel(start, visible), carousel(46, visible)]
            expected = replace(self.expected, picture_mode=start)
            self.assertEqual(await set_mode(self.shell, self.probe, expected, end), end)
            self.assertEqual(self.events, ["CENTER", key, key])

    async def test_dolby_stops_on_skipped_step_or_unexpected_mode(self):
        self.tv.values["picture_mode"] = 51
        self.transitions = [0]
        self.menus = [panel(51), carousel(51, (51, 46, 47))]
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, replace(self.expected, picture_mode=51), 47)
        self.assertEqual(self.events, ["CENTER", "RIGHT"])

    async def test_menu_changed_between_capture_and_key_is_not_retried(self):
        async def interrupted(command):
            if " && input " in command:
                self.events.append("REJECTED")
                return "TCL_MODE_STOP"
            return await self.shell(command)

        with self.assertRaises(ContextError):
            await set_mode(interrupted, self.probe, self.expected, 5)
        self.assertEqual(self.events, ["REJECTED"])
        self.assertEqual(len(self.dismissals), 1)

    async def test_changed_signal_between_menu_and_key_blocks_input(self):
        async def signal_changed(command):
            if command == _TREE:
                self.signal = "hdr10"
            return await self.shell(command)

        with self.assertRaises(ContextError):
            await set_mode(signal_changed, self.probe, self.expected, 5)
        self.assertFalse(self.events)

    async def test_mode_rejects_unmapped_origin_app_and_ambiguous_menu(self):
        with self.assertRaises(ValueError):
            await set_mode(self.shell, self.probe, replace(self.expected, picture_mode=39), 0)
        app = SourceObservation("APP", "apps", "sdr", "com.example")
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, replace(self.expected, input=app), 1)
        self.assertFalse(self.mode_opened)
        initial = panel(0)
        for xml in (menu("broken"), panel(1), initial.replace("com.android.tv.settings", "com.example"),
                    initial.replace('focused="true"', 'focused="false"'),
                    initial.replace("Pré-definição de imagens", "Modo de som"),
                    initial.replace("picture:abc123:0", "PopupWindow:123"),
                    initial.replace("=ON", "=OFF")):
            self.menus = [xml]
            with self.subTest(xml=xml), self.assertRaises(ContextError):
                await set_mode(self.shell, self.probe, self.expected, 5)
        self.assertFalse(self.events)

    async def test_carousel_refuses_wrong_title_missing_option_or_changed_window(self):
        valid = carousel(0, (0, 5))
        for xml in (valid.replace("Pré-definição de imagens", "Som"),
                    valid.replace("picture:abc123:0", "picture:b33f:0"),
                    valid.replace('selected="true"', 'selected="false"'),
                    carousel(0, (0, 5, 5)), carousel(0, (0, 1)), carousel(5, (0, 5)),
                    carousel(0, (0, 51, 5))):
            self.menus = [panel(0), xml]
            self.events = []
            with self.subTest(xml=xml), self.assertRaises(ContextError):
                await set_mode(self.shell, self.probe, self.expected, 5)
            self.assertEqual(self.events, ["CENTER"])

    async def test_mode_change_must_be_read_back(self):
        self.keep_mode = True
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, self.expected, 5)
        self.assertEqual(self.events, ["CENTER", "RIGHT"])
