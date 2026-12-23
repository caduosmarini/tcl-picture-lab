"""Exercise optional picture controls on a simulated, verified Android TV."""

from dataclasses import replace
import subprocess
import unittest

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.picture_extras import (
    FOCUS, mode_options, set_filter, set_temporary_backlight,
)
from custom_components.tcl_picture_lab.protocol import DisplayError, SETTINGS, UnsupportedFirmware
from custom_components.tcl_picture_lab.source_probe import (
    INPUT_PROPERTY, POWER_COMMAND, PictureObservation, SourceObservation, SourceProbe,
)
from test_protocol import FakeShell, parcel
from test_source_probe import SHELL, controller, logical, power


SCREEN = power([logical(0, "INTERNAL")], [controller(0)])


class ExtrasTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tv = FakeShell()
        self.tv.values.update(picture_mode=0, blue_light_filter=0)
        self.expected = PictureObservation(SourceObservation("HW15", "HDMI1", "unknown"), 0)
        self.raw = "HW15"
        self.signal = "unknown"
        self.screen = SCREEN
        self.writes = []
        self.after_write = None
        self.before_write = None

        async def signal_provider(source, raw):
            return self.signal

        self.probe = SourceProbe(self.shell, {"HW15": "HDMI1", "HW16": "HDMI2"}, signal_provider)

    async def shell(self, command):
        if command == POWER_COMMAND:
            return self.screen
        if command == INPUT_PROPERTY:
            return self.raw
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
        ):
            for value in invalid:
                with self.subTest(value=value), self.assertRaises((ValueError, DisplayError)):
                    await action(self.shell, self.probe, self.expected, value)
        self.assertFalse(self.tv.commands or self.writes)

    async def test_requires_matching_firmware(self):
        self.tv.sha = "f" * 64
        for action, value in ((set_filter, True), (set_temporary_backlight, 33)):
            with self.assertRaises(UnsupportedFirmware):
                await action(self.shell, self.probe, self.expected, value)
        self.assertFalse(any("service call" in command for command in self.tv.commands))

    async def test_stale_mode_unknown_input_and_screen_off_block_every_adjustment(self):
        missing = replace(self.expected, input=SourceObservation(None, "unknown", "unknown"))
        stale = replace(self.expected, picture_mode=1)
        for action, value in ((set_filter, True), (set_temporary_backlight, 33)):
            with self.assertRaises(ContextError):
                await action(self.shell, self.probe, missing, value)
            with self.assertRaises((ContextError, DisplayError)):
                await action(self.shell, self.probe, stale, value)
            self.screen = SCREEN.replace("=ON", "=OFF")
            with self.assertRaises(ContextError):
                await action(self.shell, self.probe, self.expected, value)
            self.screen = SCREEN
        self.assertFalse(self.writes)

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

    def test_options_are_restricted_to_the_current_mode_family(self):
        self.assertEqual(set(mode_options(0)), {0, 1, 2, 3, 4, 5, 60})
        self.assertEqual(mode_options(51), {51: "Dolby Visão IQ", 46: "Filme brilhante", 47: "Filme escuro"})
        self.assertEqual(mode_options(39), {})
        self.assertEqual(mode_options(True), {})


@unittest.skipUnless(SHELL, "Requires a local POSIX shell")
class FocusTests(unittest.TestCase):
    def test_only_one_focused_tcl_tv_activity_confirms_playback(self):
        header = "Display: mDisplayId=0\n"
        window = "  mCurrentFocus=Window{a3c1 u0 com.tcl.tv/com.tcl.tv.TVActivity}"
        player = header + window
        app = "  mCurrentFocus=Window{b4e2 u0 com.example.app/.Activity}"
        for sample, expected in (
            (player, "player"),
            ("Display: mDisplayId=2\n  mCurrentFocus=null\n" + player, "player"),
            (player + "\nDisplay: mDisplayId=2\n" + app, "player"),
            (header + app + "\nDisplay: mDisplayId=2\n" + window, "other"),
            (window, "other"),
            (player.replace("tv.TVActivity", "player.TVActivity"), "player"),
            (player.replace("com.tcl.tv/", "com.example.app/"), "other"),
            (player.replace("TVActivity", "SettingsActivity"), "other"),
            (player + "\n" + app, "other"),
            (player + "\n" + player, "other"),
            (app, "other"), ("mCurrentFocus=null", "other"), ("", "other"),
        ):
            with self.subTest(sample=sample):
                script = 'dumpsys() { test "$*" = "window displays" && cat; }; ' + FOCUS
                result = subprocess.run(
                    [SHELL, "-c", script], input=sample + "\n", text=True, capture_output=True,
                    check=True, timeout=5,
                )
                self.assertEqual(result.stderr, "")
                self.assertEqual(result.stdout.splitlines(), [expected])
