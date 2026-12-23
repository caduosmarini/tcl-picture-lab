"""Test the effective TCL media route and raw audio readings offline."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

from custom_components.tcl_picture_lab.audio import ARC, AUDIO_COMMAND, TV, parse_audio, parse_route


ROUTE = {TV: "Devices: speaker(2)", ARC: "Devices: hdmi_earc(40001)"}
CEC = "mSystemAudioActivated: true\nmArcEstablished: true"
SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


class AudioReadingTests(unittest.TestCase):
    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    def test_shell_filter_keeps_music_only_even_if_its_devices_line_is_missing(self):
        # A route from the alarm or voice stream must never authorize a route change.
        script = (
            "dumpsys() { cat; }; "
            'settings() { case "$*" in '
            '"get global tcl_device_out_type") echo 16 ;; '
            '"--user current list system") echo unrelated=ignored; echo tcl_sys_audio_balance=-7 ;; '
            '*) echo unexpected >&2 ;; esac; }; '
            + AUDIO_COMMAND
        )
        for devices, expected in ((ROUTE[ARC], ARC), ("Devices: bt_demo", None), ("", None)):
            sample = (
                "- STREAM_VOICE_CALL:\n  Devices: speaker(2)\n"
                f"- STREAM_MUSIC:\n  {devices}\n"
                "- STREAM_ALARM:\n  Devices: speaker(2)\n"
            )
            result = subprocess.run(
                [SHELL, "-c", script], input=sample, text=True,
                capture_output=True, timeout=5, check=True,
            )
            self.assertNotIn("bt_demo", result.stdout)
            self.assertNotIn("unrelated", result.stdout)
            self.assertEqual(result.stderr, "")
            self.assertEqual(parse_audio(result.stdout), {
                "audio_route": expected, "audio_output_mode": 16, "balance": -7,
            })

    def test_only_unambiguous_explicit_output_preferences_are_parsed(self):
        for value in ("2", "16"):
            sample = f"{ROUTE[TV]}\ntcl_device_out_type={value}"
            self.assertEqual(parse_audio(sample), {"audio_route": TV, "audio_output_mode": int(value)})
        for value in ("", "null", "1", "4", "32", "02", "2.0", "-2", "2 ", "2\ntcl_device_out_type=2",
                      "2\ntcl_device_out_type=16", "2\ntcl_device_out_type=unknown"):
            with self.subTest(value=value):
                sample = f"{ROUTE[TV]}\ntcl_device_out_type={value}"
                self.assertEqual(parse_audio(sample), {"audio_route": TV})

    def test_only_an_unambiguous_media_route_counts(self):
        for row in ("speaker", "speaker(2)"):
            self.assertEqual(parse_route(f"  Devices: {row}\r\n"), TV)
        for row in ("hdmi_arc", "hdmi_arc(40000)", "hdmi_earc", "hdmi_earc(40001)"):
            self.assertEqual(parse_route(f"Devices: {row}"), ARC)
        for response in (
            "", CEC, "other", "Devices: hdmi_arc(2)", "Devices: speaker(40000)",
            "Devices: bt_a2dp", "Devices: speaker, hdmi_arc", "Devices: hdmi_earc(40000)",
            f"{ROUTE[TV]}\n{ROUTE[ARC]}", f"{ROUTE[ARC]}\n{ROUTE[ARC]}",
        ):
            with self.subTest(response=response):
                self.assertIsNone(parse_route(response))

    def test_raw_sound_fields_are_separate_from_the_confirmed_route(self):
        response = "\n".join([
            ROUTE[TV], "tcl_sys_audio_sound_mode=5", "tcl_sys_audio_balance=-7",
            "tcl_sys_audio_night_mode=1", "tcl_sys_audio_atmos=0", "tcl_sys_audio_spdif_delay=30",
            *(f"tcl_sys_audio_eq_band_{i}={i - 3}" for i in range(7)),
            "tcl_sys_audio_other=20", "tcl_sys_audio_eq_band_7=6",
        ])
        self.assertEqual(parse_audio(response), {
            "audio_route": TV, "sound_mode": 5, "balance": -7, "night_mode": 1,
            "atmos": 0, "spdif_delay": 30, **{f"eq{i}": i - 3 for i in range(7)},
        })

    def test_duplicate_or_invalid_settings_do_not_become_values(self):
        self.assertEqual(parse_audio("\n".join([
            CEC, "tcl_sys_audio_balance=3", "tcl_sys_audio_balance=3",
            "tcl_sys_audio_night_mode=false", "tcl_sys_audio_eq_band_0=1.5",
            "tcl_sys_audio_atmos=0", "tcl_sys_audio_sound_mode=1234567",
        ])), {"audio_route": None, "atmos": 0})
