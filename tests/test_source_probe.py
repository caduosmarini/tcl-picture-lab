import os
from pathlib import Path
import shutil
import subprocess
import unittest

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.source_probe import (
    CHANNEL_PLUS, CHANNEL_PLUS_CHECK,
    APP_COMMAND, HDMI_COMMAND, INPUT_PROPERTY, POWER_COMMAND, SourceProbe, ambient_backlight,
    hdmi_source, input_identifier, normalize_signal, parse_input_map, screen_is_on,
)


SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


def logical(display, kind, enabled="true"):
    return f"Display {display}:\nmDisplayId={display}\nmIsEnabled={enabled}\nbase={display} {kind}"


def controller(display, state="ON", ready="true"):
    return (f"Display Power Controller:\nmDisplayId={display}\nDisplay Power State:\n"
            f"mScreenState={state}\nmScreenReady={ready}")


def power(displays, controllers):
    return "\n".join((
        "mWakefulness=Awake", "mWakefulnessChanging=false",
        f"Logical Displays: size={len(displays)}", *displays,
        f"Display Power Controllers: size={len(controllers)}", *controllers, "TCL_DISPLAY_END",
    ))


class ScreenTests(unittest.TestCase):
    def test_screen_must_be_awake_stable_and_unambiguous(self):
        on = power([logical(0, "INTERNAL")], [controller(0)])
        self.assertTrue(screen_is_on(on))
        self.assertTrue(screen_is_on(on.replace("\n", "\r\n  ")))
        for invalid in (
            on.replace("Awake", "Asleep"), on.replace("false", "true"),
            on.replace("=ON", "=OFF"), on.replace("size=1", "size=2"),
            on.replace("Ready=true", "Ready=false"), on + "\nmScreenState=OFF",
            on.replace("INTERNAL", "VIRTUAL"), on.replace("base=0", "base=1"),
            on.replace("Enabled=true", "Enabled=false"), on.replace("mDisplayId=0", "mDisplayId=3", 1),
            "mScreenState=ON", "Permission denied", "",
        ):
            with self.subTest(response=invalid):
                self.assertFalse(screen_is_on(invalid))

    def test_virtual_display_does_not_determine_internal_screen_state(self):
        displays = [logical(0, "INTERNAL"), logical(3, "VIRTUAL")]
        for secondary in (controller(3), controller(3, "OFF"), controller(3, "DOZE", "false")):
            self.assertTrue(screen_is_on(power(displays, [controller(0), secondary])))
            self.assertTrue(screen_is_on(power(displays[::-1], [controller(0), secondary])))
            self.assertTrue(screen_is_on(power(displays, [secondary, controller(0)])))
        for main in (controller(0, "OFF"), controller(0, "DOZE"), controller(0, "ON", "false")):
            self.assertFalse(screen_is_on(power(displays, [controller(3), main])))
        self.assertFalse(screen_is_on(power(
            [logical(0, "INTERNAL", "false"), logical(3, "VIRTUAL")], [controller(0), controller(3)]
        )))

    def test_incomplete_duplicate_and_conflicting_controllers_are_rejected(self):
        displays = [logical(0, "INTERNAL"), logical(3, "VIRTUAL")]
        controllers = [controller(0), controller(3)]
        sample = power(displays, controllers)
        for length in range(len(sample.splitlines())):
            self.assertFalse(screen_is_on("\n".join(sample.splitlines()[:length])))
        for invalid in (
            power(displays, [controller(3)]), power(displays, [controller(0), controller(0)]),
            power(displays, [controller(0), controller(8)]), power([logical(3, "VIRTUAL")], [controller(3)]),
            power([logical(0, "INTERNAL"), logical(3, "INTERNAL")], controllers),
            power([logical(0, "INTERNAL"), logical(0, "VIRTUAL")], controllers),
            power([logical(0, "VIRTUAL"), logical(3, "INTERNAL")], controllers),
            sample.replace("mScreenReady=true", "mScreenReady=true\nmScreenReady=false", 1),
            sample.replace("base=3 VIRTUAL", "base=0 VIRTUAL"),
        ):
            with self.subTest(response=invalid):
                self.assertFalse(screen_is_on(invalid))

    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    def test_power_command_reduces_realistic_dump_without_names_or_repeated_ids(self):
        dump = "Display Devices: size=2\n  Logical Displays: size=2\n"
        for display, kind in ((0, "INTERNAL"), (3, "VIRTUAL")):
            dump += (
                f"  Display {display}:\n    mDisplayId={display}\n    mIsEnabled=true\n"
                "    mPrimaryDisplayDevice=private-device\n"
                f'    mBaseDisplayInfo=DisplayInfo{{"private-name", displayId {display}, '
                f'type {kind}, uniqueId "private-device", owner private-app}}\n'
                "    mOverrideDisplayInfo=DisplayInfo{displayId 7, type EXTERNAL, private-app}\n"
            )
        dump += "Display Power Controllers: size=2\n"
        for display in (3, 0):
            dump += (
                f"Display Power Controller:\n  mDisplayId={display}\n"
                "Display Power Controller Locked State:\nDisplay Power Controller Configuration:\n"
                f"Display Power Controller Thread State:\n  mDisplayId={display}\n"
                "Display Power State:\n  mScreenState=ON\n  mScreenReady=true\n"
                f"  mDisplayId={display}\n  mDisplayId={display}\n"
            )
        self.assertLess(len(POWER_COMMAND), 1800)
        for exit_code in (0, 1):
            script = (
                'dumpsys() { case "$1" in power) echo "  mWakefulness=Awake"; '
                'echo "  mWakefulnessChanging=false"; echo private-power ;; '
                f'display) cat; return {exit_code} ;; esac; }}; ' + POWER_COMMAND
            )
            result = subprocess.run(
                [SHELL, "-c", script], input=dump, text=True,
                capture_output=True, check=True, timeout=5,
            )
            self.assertNotIn("private", result.stdout)
            self.assertEqual(result.stderr, "")
            self.assertEqual(screen_is_on(result.stdout), exit_code == 0)
            if exit_code == 0:
                self.assertEqual("\n".join(line.strip() for line in result.stdout.splitlines()), power(
                    [logical(0, "INTERNAL"), logical(3, "VIRTUAL")], [controller(3), controller(0)]
                ))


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

    async def test_hardware_mapping_requires_live_port_and_matching_source(self):
        hardware = "TvInputHardwareInfo {id=15, type=9, audio_type=0, hdmi_port=1, cable_connection_status=2}"
        ports = f"{hardware}\n15: {self.raw}\n{self.raw}"
        self.assertEqual(hdmi_source(self.raw, ports), "HDMI1")
        self.assertEqual(hdmi_source(self.raw, ports.replace("id=15", "id=18")), "unknown")
        self.assertEqual(hdmi_source(self.raw, ports.replace("15: ", "16: ")), "unknown")
        self.assertEqual(hdmi_source(self.raw, hardware + "\n" + ports), "unknown")
        with self.assertRaises(ContextError):
            hdmi_source(self.raw, ports + "\nHW16")

    async def test_automatic_input_brackets_the_port_check_in_one_call(self):
        hardware = "TvInputHardwareInfo {id=15, type=9, audio_type=0, hdmi_port=2, cable_connection_status=2}"
        response = f"{self.raw}\n{hardware}\n15: {self.raw}\n{self.raw}"

        async def shell(command):
            self.calls.append(command)
            return response

        probe = SourceProbe(shell, {}, self.probe.signal_provider)
        observation = await probe.observe_source()
        self.assertEqual(observation.source, "HDMI2")
        self.assertEqual(self.calls, [HDMI_COMMAND])
        self.assertTrue(HDMI_COMMAND.startswith(INPUT_PROPERTY + "; "))
        self.assertTrue(HDMI_COMMAND.endswith("; " + INPUT_PROPERTY))
        for response in (response.rsplit("\n", 1)[0], response + "0", self.raw):
            with self.assertRaises(ContextError):
                await probe.observe_source()

    async def test_channel_plus_requires_the_session_focus_and_a_stable_input(self):
        async def shell(command):
            if command == HDMI_COMMAND:
                return f"{CHANNEL_PLUS}\n{CHANNEL_PLUS}"
            self.assertEqual(command, CHANNEL_PLUS_CHECK)
            return evidence

        probe = SourceProbe(shell, {}, self.probe.signal_provider)
        evidence = f"{CHANNEL_PLUS}\ntv-focus\n{CHANNEL_PLUS}"
        self.assertEqual((await probe.observe_source()).source, "tv")
        for evidence in (f"other\ntv-focus\n{CHANNEL_PLUS}", f"{CHANNEL_PLUS}\nother\n{CHANNEL_PLUS}",
                         f"{CHANNEL_PLUS}\nother\ntv-focus\n{CHANNEL_PLUS}", CHANNEL_PLUS):
            self.assertEqual((await probe.observe_source()).source, "unknown")
        evidence = f"{CHANNEL_PLUS}\ntv-focus\nHW15"
        with self.assertRaises(ContextError):
            await probe.observe_source()

    async def test_cec_does_not_guess_from_alias_or_replace_explicit_map(self):
        self.raw = "com.tcl.tvinput/.TvPassThroughService/HDMI100004"
        ports = (
            f"4: {self.raw}\n"
            "port_id: 1, type: HDMI_OUT, address: 0x1000, cec: true\n"
            "mActiveSource: (0x04, 0x1000)\n"
            f"{self.raw}"
        )
        self.assertEqual(hdmi_source(self.raw, ports), "HDMI1")
        for incomplete in (
            ports.replace("0x04", "0x08"),
            ports.replace("address: 0x1000", "address: 0x4000"),
            ports.replace("0x04, 0x1000", "0x04, 0x3000"),
            ports.replace("4: ", "8: "),
            self.raw,
        ):
            self.assertEqual(hdmi_source(self.raw, incomplete), "unknown")
        self.assertEqual((await self.probe.observe_source()).source, "unknown")
        self.assertNotIn(HDMI_COMMAND, self.calls)

    async def test_missing_input_does_not_invent_context(self):
        self.raw = "unknown"
        observation = await self.probe.observe(self.mode)
        self.assertIsNone(observation.input.raw_input)
        self.assertFalse(observation.current_identified)
        self.assertEqual(self.calls, ["getprop sys.tcl.inputid unknown"] * 2)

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
