"""Verify that a direct picture selection sends no navigation keys."""

import unittest
from unittest.mock import AsyncMock

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.direct_picture import set_mode, supported
from custom_components.tcl_picture_lab.picture_extras import FOCUS
from custom_components.tcl_picture_lab.protocol import DisplayError, SETTINGS, UnsupportedFirmware
from custom_components.tcl_picture_lab.source_probe import PictureObservation, SourceObservation
from test_protocol import FakeShell, parcel


class DirectPictureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tv = FakeShell()
        self.tv.values["picture_mode"] = 51
        self.expected = PictureObservation(SourceObservation("HW16", "HDMI2", "dolby_vision"), 51)
        self.probe = AsyncMock()
        self.probe.observe_source.return_value = self.expected.input
        self.probe.screen_on.return_value = True
        self.probe.observe.return_value = PictureObservation(self.expected.input, 46)
        self.writes = []
        self.ignore = False
        self.focus = "player"

    async def shell(self, command):
        if command == FOCUS:
            return self.focus
        self.assertNotIn("am start", command)
        self.assertNotIn("input keyevent", command)
        if command.startswith("service call tcl_tv_display 26 "):
            self.writes.append(command)
            if not self.ignore:
                self.tv.values["picture_mode"] = int(command.split()[7])
            return parcel(1)
        return await self.tv(command)

    async def test_single_direct_application_and_noop(self):
        self.assertEqual(await set_mode(self.shell, self.probe, self.expected, 46), 46)
        self.assertEqual(await set_mode(self.shell, self.probe, self.probe.observe.return_value, 46), 46)
        self.assertEqual(self.writes, ["service call tcl_tv_display 26 i32 0 i32 46 i32 2 i32 2"])
        self.assertFalse(SETTINGS["picture_mode"].writable)

    async def test_focus_and_exact_family_are_required(self):
        self.assertTrue(supported(self.tv.firmware, self.expected))
        self.assertFalse(supported("other", self.expected))
        self.assertFalse(supported(self.tv.firmware, PictureObservation(self.expected.input, 0)))
        for signal in ("sdr", "hdr10", "hlg"):
            with self.subTest(signal=signal):
                self.assertFalse(supported(self.tv.firmware, PictureObservation(
                    SourceObservation("HW16", "HDMI2", signal), 51)))
        self.focus = "other"
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, self.expected, 46)
        self.assertEqual(self.writes, [])

    async def test_reject_incompatible_mode_unidentified_input_or_other_firmware(self):
        for code in (None, False, 5, 60, 16, "46"):
            with self.assertRaises(ValueError):
                await set_mode(self.shell, self.probe, self.expected, code)
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, PictureObservation(
                SourceObservation("APP", "apps", "dolby_vision", "example.video"), 51), 46)
        self.tv.firmware = "other"
        with self.assertRaises(UnsupportedFirmware):
            await set_mode(self.shell, self.probe, self.expected, 46)
        self.assertEqual(self.writes, [])

    async def test_input_or_power_changes_before_sending(self):
        self.probe.observe_source.side_effect = [self.expected.input, SourceObservation("HW17", "HDMI3", "sdr")]
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, self.expected, 46)
        self.probe.observe_source.side_effect = None
        self.probe.screen_on.side_effect = [True, False]
        with self.assertRaises(ContextError):
            await set_mode(self.shell, self.probe, self.expected, 46)
        self.assertEqual(self.writes, [])

    async def test_no_retry_or_menu_on_unconfirmed_selection(self):
        self.ignore = True
        with self.assertRaises(DisplayError):
            await set_mode(self.shell, self.probe, self.expected, 46)
        self.assertEqual(len(self.writes), 1)
