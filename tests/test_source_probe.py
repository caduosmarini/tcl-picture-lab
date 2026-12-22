import unittest

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.source_probe import (
    APP_COMMAND, INPUT_PROPERTY, SourceProbe, ambient_backlight, input_identifier,
    normalize_signal, parse_input_map,
)


class SourceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.raw = "com.tcl.tvinput/.TvPassThroughService/HW15"
        self.signal = "SDR"
        self.calls = []

        async def shell(command):
            self.calls.append(command)
            if command == INPUT_PROPERTY:
                return self.raw
            if command == APP_COMMAND:
                return "mCurrentFocus=Window{ab u0 com.example.player/.MainActivity}"
            raise AssertionError(command)

        async def signal_provider(source, raw):
            return self.signal

        self.probe = SourceProbe(shell, parse_input_map('{"HDMI1":["HW15"],"HDMI4":["HW18","HDMI400008"],"apps":["APP"]}'), signal_provider)

    async def mode(self):
        return 60

    async def test_hdmi_and_format_are_independent(self):
        observation = await self.probe.observe(self.mode)
        self.assertEqual(observation.video_context.source, "HDMI1")
        self.assertEqual(observation.video_context.signal, "sdr")
        self.assertEqual(observation.video_context.picture_mode, 60)
        self.signal = "Dolby Vision"
        self.assertEqual((await self.probe.observe(self.mode)).video_context.signal, "dolby_vision")

    async def test_unknown_signal_does_not_create_a_preset_context(self):
        self.signal = "HDR supported: HDR10, Dolby Vision"
        observation = await self.probe.observe(self.mode)
        self.assertTrue(observation.current_identified)
        self.assertFalse(observation.video_context.known)

    async def test_unknown_mapping_blocks_current_control(self):
        self.raw = "com.tcl.tvinput/.TvPassThroughService/HW999"
        observation = await self.probe.observe(self.mode)
        self.assertFalse(observation.current_identified)
        self.assertEqual(observation.input.raw_input, self.raw)

    async def test_confirmed_cec_alias_and_apps(self):
        self.raw = "HDMI400008"
        self.assertEqual((await self.probe.observe(self.mode)).video_context.source, "HDMI4")
        self.raw = "APP"
        self.assertEqual((await self.probe.observe(self.mode)).video_context.app, "com.example.player")

    async def test_context_change_during_identification(self):
        async def changing_mode():
            self.raw = "HW18"
            return 60
        with self.assertRaises(ContextError):
            await self.probe.observe(changing_mode)

    def test_invalid_mappings_and_results(self):
        for mapping in ('{"HDMI1":["HW15"],"HDMI2":["HW15"]}', '{"HDMI9":["HW15"]}', '{"HDMI1":["bad / ID"]}', '[]'):
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                parse_input_map(mapping)
        for response in ("", "null", "Permission denied", "HW15\nHW18"):
            self.assertIsNone(input_identifier(response))
        self.assertEqual(normalize_signal("HDR10+"), "hdr10plus")
        self.assertEqual(normalize_signal("HDR"), "unknown")

    def test_ambient_clamps_and_rejects_invalid_ranges(self):
        self.assertEqual(ambient_backlight(0, dark_lux=5, bright_lux=100, low=20, high=80), 20)
        self.assertEqual(ambient_backlight(1000, dark_lux=5, bright_lux=100, low=20, high=80), 80)
        self.assertEqual(ambient_backlight(50, dark_lux=0, bright_lux=100, low=20, high=80), 50)
        for value in (float("nan"), float("inf"), -1):
            with self.assertRaises(ValueError):
                ambient_backlight(value)
        with self.assertRaises(ValueError):
            ambient_backlight(10, dark_lux=200, bright_lux=100)
