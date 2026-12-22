import unittest

from custom_components.tcl_picture_lab.context import (
    ApplyResult,
    ContextError,
    Preset,
    PresetController,
    VideoContext,
)


APPLE_TV_SDR = VideoContext("HDMI1", "sdr", 0)
APPLE_TV_HDR = VideoContext("HDMI1", "hdr10", 0)
APPLE_TV_DV = VideoContext("HDMI1", "dolby_vision", 0)
OTHER_INPUT = VideoContext("HDMI2", "sdr", 0)
OTHER_MODE = VideoContext("HDMI1", "sdr", 1)


class FakeTV:
    def __init__(self, context=APPLE_TV_SDR):
        self.context = context
        self.values = {"backlight": 22, "contrast": 55}
        self.writes = []
        self.change_during_read = None
        self.change_during_write = None
        self.fail_setting = None
        self.ignore_setting = None

    async def get_context(self):
        return self.context

    async def read(self, setting):
        if self.change_during_read == setting:
            self.context = OTHER_INPUT
        return self.values[setting]

    async def write(self, setting, value):
        self.writes.append((setting, value))
        if self.change_during_write == setting:
            self.context = OTHER_INPUT
        if self.fail_setting == setting:
            raise RuntimeError("TV disconnected")
        if self.ignore_setting != setting:
            self.values[setting] = value
        return self.values[setting]

    def validate(self, setting, value):
        if setting not in self.values or not 0 <= value <= 100:
            raise ValueError("unsupported setting or value")

    def controller(self):
        return PresetController(self.get_context, self.read, self.write, self.validate)


class ContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_active_context(self):
        tv = FakeTV()
        result = await tv.controller().capture("Cinema SDR", ["backlight", "contrast"])
        self.assertEqual(result.context, APPLE_TV_SDR)
        self.assertEqual(dict(result.values), tv.values)
        self.assertEqual(tv.writes, [])
        with self.assertRaises(TypeError):
            result.values["backlight"] = 99

    async def test_apply_and_skip_unchanged(self):
        tv = FakeTV()
        result = await tv.controller().apply(Preset("Cinema SDR", APPLE_TV_SDR, {"backlight": 35, "contrast": 55}))
        self.assertIsInstance(result, ApplyResult)
        self.assertTrue(result.successful)
        self.assertEqual(result.applied, ("backlight",))
        self.assertEqual(result.unchanged, ("contrast",))
        self.assertEqual(tv.writes, [("backlight", 35)])

    async def test_hdmi_hdr_and_picture_mode_are_separate(self):
        for context in (APPLE_TV_HDR, APPLE_TV_DV, OTHER_INPUT, OTHER_MODE):
            with self.subTest(context=context):
                tv = FakeTV(context)
                result = await tv.controller().apply(Preset("Cinema SDR", APPLE_TV_SDR, {"backlight": 35}))
                self.assertEqual(result.status, "context_changed")
                self.assertEqual(result.applied, ())
                self.assertEqual(tv.writes, [])

    async def test_app_presets_are_specific(self):
        netflix = VideoContext("apps", "dolby_vision", 0, "com.netflix.ninja")
        youtube = VideoContext("apps", "dolby_vision", 0, "com.google.android.youtube.tv")
        tv = FakeTV(netflix)
        result = await tv.controller().apply(Preset("Netflix", netflix, {"backlight": 35}))
        self.assertEqual(result.status, "applied")
        tv.context = youtube
        result = await tv.controller().apply(Preset("Netflix", netflix, {"backlight": 55}))
        self.assertEqual(result.status, "context_changed")
        self.assertEqual(tv.writes, [("backlight", 35)])

    async def test_unknown_context_blocks_preset_and_capture(self):
        for unknown in (VideoContext("HDMI1", "unknown", 0), VideoContext("HDMI1", "sdr", None), VideoContext("apps", "sdr", 0), VideoContext("unknown", "sdr", 0)):
            with self.subTest(unknown=unknown):
                tv = FakeTV(unknown)
                with self.assertRaises(ContextError):
                    Preset("Unknown", unknown, {"backlight": 1})
                with self.assertRaises(ContextError):
                    await tv.controller().capture("Unknown", ["backlight"])
                result = await tv.controller().apply(Preset("SDR", APPLE_TV_SDR, {"backlight": 35}))
                self.assertEqual(result.status, "context_changed")
                self.assertEqual(tv.writes, [])

    async def test_capture_stops_when_context_changes(self):
        tv = FakeTV()
        tv.change_during_read = "contrast"
        with self.assertRaises(ContextError):
            await tv.controller().capture("Unstable", ["backlight", "contrast"])
        self.assertEqual(tv.writes, [])

    async def test_transition_after_read_prevents_write(self):
        tv = FakeTV()
        tv.change_during_read = "backlight"
        result = await tv.controller().apply(Preset("SDR", APPLE_TV_SDR, {"backlight": 35}))
        self.assertEqual(result.status, "context_changed")
        self.assertEqual(result.uncertain_setting, None)
        self.assertEqual(tv.writes, [])

    async def test_context_change_after_write_stops_without_rollback(self):
        tv = FakeTV()
        tv.change_during_write = "contrast"
        result = await tv.controller().apply(Preset("SDR", APPLE_TV_SDR, {"backlight": 35, "contrast": 60}))
        self.assertEqual(result.status, "context_changed")
        self.assertEqual(result.applied, ("backlight",))
        self.assertEqual(result.failed_setting, "contrast")
        self.assertEqual(result.uncertain_setting, "contrast")
        self.assertEqual(result.final_context, OTHER_INPUT)
        self.assertEqual(tv.writes, [("backlight", 35), ("contrast", 60)])

    async def test_partial_transport_failure(self):
        tv = FakeTV()
        tv.fail_setting = "contrast"
        result = await tv.controller().apply(Preset("SDR", APPLE_TV_SDR, {"backlight": 35, "contrast": 60}))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.applied, ("backlight",))
        self.assertEqual(result.uncertain_setting, "contrast")
        self.assertEqual(tv.writes, [("backlight", 35), ("contrast", 60)])

    async def test_readback_mismatch(self):
        tv = FakeTV()
        tv.ignore_setting = "backlight"
        result = await tv.controller().apply(Preset("SDR", APPLE_TV_SDR, {"backlight": 35, "contrast": 60}))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.applied, ())
        self.assertEqual(result.uncertain_setting, "backlight")
        self.assertEqual(tv.writes, [("backlight", 35)])

    async def test_invalid_later_setting_is_prevalidated(self):
        tv = FakeTV()
        for value in ({"backlight": 35, "contrast": 101}, {"backlight": 35, "unsupported": 1}):
            result = await tv.controller().apply(Preset("SDR", APPLE_TV_SDR, value))
            self.assertEqual(result.status, "failed")
            self.assertEqual(tv.writes, [])

    def test_picture_mode_cannot_be_a_preset_adjustment(self):
        with self.assertRaises(ValueError):
            Preset("Mode", APPLE_TV_SDR, {"picture_mode": 2})


if __name__ == "__main__":
    unittest.main()
