"""Offline tests for ambient light sampling and SDR backlight decisions."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from custom_components.tcl_picture_lab.ambient import AmbientBacklight
from legacy.ambient import LIGHT_COMMAND, parse_light
from custom_components.tcl_picture_lab.context import VideoContext
from custom_components.tcl_picture_lab.source_probe import ambient_backlight


HEADER = "  Light Sensor GT4315_DALS_Z1: last 50 events"
ACTIVE = " Light Sensor GT4315_DALS_Z1 0x00000000 | status: active | pending flush events 0 "
PREVIOUS = " 49 (ts=13829.728328535, wall=13:22:25.088) 118.00, 2467.00, 0.00, "
LATEST = " 50 (ts=13830.730084785, wall=13:22:26.089) 120.50, 2419.00, 0.00, "
UPTIME = "13831.40 35202.70"
SAMPLE = "\n".join([HEADER, ACTIVE, PREVIOUS, LATEST, UPTIME])
SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    # Git for Windows may expose sh only inside the bundled shell.
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


class LightTests(unittest.TestCase):
    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    def test_command_filters_sensorservice_on_device(self):
        # Supply a fake dump over stdin and a fixed uptime, with no ADB or TV.
        other = "  Other Sensor: last 50 events\n" + LATEST.replace("120.50", "13.00")
        dump = "\n".join([
            other, HEADER, PREVIOUS.replace(" 49 ", " 48 "), PREVIOUS, LATEST,
            other, " Unrelated session", ACTIVE, " Other Sensor | status: active |",
        ])
        script = (
            'dumpsys() { test "$1" = sensorservice && command cat; }; '
            f'cat() {{ test "$1" = /proc/uptime && echo "{UPTIME}"; }}; '
            + LIGHT_COMMAND
        )
        result = subprocess.run(
            [SHELL, "-c", script], input=dump, text=True, capture_output=True, check=True, timeout=5
        )
        self.assertEqual(result.stdout.strip(), SAMPLE.strip())
        self.assertEqual(result.stderr, "")

    def test_first_channel_only_and_monotonic_time(self):
        result = parse_light(SAMPLE.replace("13:22:26", "00:00:00").replace("\n", "\r\n"))
        self.assertEqual(result, {"lux": 120.5, "light_status": "ok"})
        self.assertEqual(parse_light(SAMPLE.replace("120.50", "0.00"))["lux"], 0.0)
        self.assertEqual(parse_light(SAMPLE.replace(UPTIME, "13830.73 0.01"))["lux"], 120.5)

    def test_saturation_cannot_fall_back_to_other_channels(self):
        for lux in ("255.00", "256.00"):
            sample = SAMPLE.replace("118.00", "255.00").replace("120.50", lux)
            self.assertEqual(parse_light(sample), {"lux": None, "light_status": "saturated"})

    def test_first_event_after_startup(self):
        sample = "\n".join([
            ACTIVE, HEADER.replace("50 events", "1 event"), LATEST.replace(" 50 ", " 1 "), UPTIME,
        ])
        self.assertEqual(parse_light(sample), {"lux": 120.5, "light_status": "ok"})

    def test_old_event(self):
        result = parse_light(SAMPLE.replace(UPTIME, "13836.00 35202.70"))
        self.assertEqual(result, {"lux": None, "light_status": "stale"})

    def test_missing_ambiguous_inactive_or_malformed_data(self):
        for sample in (
            None, "", UPTIME, SAMPLE.replace(HEADER, ""), SAMPLE.replace(ACTIVE, ""),
            SAMPLE.replace("active", "inactive"), SAMPLE.replace("GT4315_DALS_Z1", "OTHER"),
            ACTIVE + "\n" + SAMPLE, HEADER + "\n" + SAMPLE, SAMPLE.replace(UPTIME, ""),
            SAMPLE.replace(UPTIME, "13829.00 0.01"), SAMPLE.replace("13829.", "13831."),
            SAMPLE.replace(PREVIOUS, ""), SAMPLE.replace(LATEST, ""), SAMPLE.replace(" 50 (", " 48 ("),
            SAMPLE.replace("120.50", "NaN"), SAMPLE.replace("120.50", "-1.00"),
        ):
            with self.subTest(sample=sample):
                self.assertEqual(parse_light(sample), {"lux": None, "light_status": "unavailable"})


class AmbientBacklightTests(unittest.TestCase):
    def setUp(self):
        self.auto = AmbientBacklight()
        self.context = VideoContext("HDMI1", "sdr", 51)
        self.light = parse_light(SAMPLE)

    def propose(self, current=20):
        return self.auto.target(self.context, self.light, current, enabled=True)

    def test_default_disabled_then_two_cycles_and_reset(self):
        for _ in range(2):
            self.assertIsNone(self.auto.target(self.context, self.light, 20))
        self.assertIsNone(self.propose())
        self.light["lux"] = 125.0
        self.assertEqual(self.propose(), ambient_backlight(125.0))
        self.assertIsNone(self.propose())
        self.auto.reset()
        self.assertIsNone(self.propose())

    def test_ineligible_context_discards_confirmation(self):
        for context in (
            None, VideoContext("HDMI1", "unknown", 51), VideoContext("unknown", "sdr", 51),
            VideoContext("tv", "sdr", None), VideoContext("apps", "sdr", 51),
            *(VideoContext("HDMI1", signal, 51) for signal in ("hdr10", "hdr10plus", "hlg", "dolby_vision")),
        ):
            with self.subTest(context=context):
                self.auto.reset()
                self.assertIsNone(self.propose())
                for _ in range(2):
                    self.assertIsNone(self.auto.target(context, self.light, 20, enabled=True))
                self.assertIsNone(self.propose())

    def test_invalid_sensor_or_current_or_revoked_permission_discards_confirmation(self):
        for light, current, enabled in (
            (None, 20, True), ({}, 20, True), ({"light_status": "stale", "lux": 2}, 20, True),
            (parse_light(SAMPLE.replace("120.50", "255.00")), 20, True),
            *((dict(light_status="ok", lux=value), 20, True)
              for value in (None, True, -1, 255, float("nan"), float("inf"))),
            *((self.light, current, True) for current in (None, False, -1, 101, 20.0)),
            (self.light, 20, False), (self.light, 20, 1),
        ):
            with self.subTest(light=light, current=current, enabled=enabled):
                self.auto.reset()
                self.assertIsNone(self.propose())
                for _ in range(2):
                    self.assertIsNone(self.auto.target(self.context, light, current, enabled=enabled))
                self.assertIsNone(self.propose())

    def test_context_or_manual_value_change_starts_new_confirmation(self):
        self.assertIsNone(self.propose())
        self.context = VideoContext("HDMI2", "sdr", 51)
        self.assertIsNone(self.propose())
        self.context = VideoContext("HDMI2", "sdr", 52)
        self.assertIsNone(self.propose())
        self.assertIsNone(self.propose(25))
        self.assertEqual(self.propose(25), ambient_backlight(self.light["lux"]))

    def test_deadband_and_direction_changes(self):
        self.auto = AmbientBacklight(dark_lux=0, bright_lux=100, low=0, high=100, min_change=5)
        for lux in (50, 54, 46, 60, 49, 81, 20, 70, 45):
            self.light["lux"] = lux
            self.assertIsNone(self.propose(50))
        self.light["lux"] = 40
        self.assertEqual(self.propose(50), 40)

    def test_invalid_settings(self):
        for settings in ({"min_change": 0}, {"min_change": True}, {"min_change": 101}, {"low": 90}):
            with self.assertRaises(ValueError):
                AmbientBacklight(**settings)
