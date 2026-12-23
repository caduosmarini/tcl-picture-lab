"""Test the guarded TCL audio preference using only simulated shell responses."""

from asyncio import to_thread
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from custom_components.tcl_picture_lab import audio, direct_audio
from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.protocol import REFERENCE_PROFILE
from custom_components.tcl_picture_lab.transport import TransportError


READ = direct_audio.STATE_COMMAND
FIRMWARE = "V8-T653T01-LF1V632"
GET = "settings get global tcl_device_out_type"
PUT = "settings put global tcl_device_out_type"
SENT = "TCL_AUDIO_SENT"
STOP = "TCL_AUDIO_STOP"
TV = "mode=2\nDevices: speaker(2)"
ARC = "mode=16\nDevices: hdmi_arc(40000)"
EARC = "mode=16\nDevices: hdmi_earc(40001)"
AUTO_TV = "mode=1\nDevices: speaker(2)"
AUTO_ARC = "mode=1\nDevices: hdmi_arc(40000)"
SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


class DirectAudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sleep = AsyncMock()
        self.guard = AsyncMock(return_value=True)
        self.enterContext(patch.object(direct_audio, "asyncio", SimpleNamespace(sleep=self.sleep)))

    def test_support_requires_exact_firmware_and_matching_mode_and_route(self):
        for route, mode in ((audio.TV, 2), (audio.ARC, 16)):
            extras = {"audio_output_mode": mode, "audio_route": route}
            self.assertTrue(direct_audio.supported(FIRMWARE, extras))
            for firmware in (None, "", "V8-T653T01-LF1V631", FIRMWARE + "a"):
                self.assertFalse(direct_audio.supported(firmware, extras))
            for invalid in (None, False, 1, 4, "2", float(mode), 18 - mode):
                self.assertFalse(direct_audio.supported(FIRMWARE, {**extras, "audio_output_mode": invalid}))
            for invalid in (None, True, "Bluetooth", [route]):
                self.assertFalse(direct_audio.supported(FIRMWARE, {**extras, "audio_route": invalid}))
            self.assertFalse(direct_audio.supported(FIRMWARE, {"audio_output_mode": mode}))
            self.assertFalse(direct_audio.supported(FIRMWARE, {"audio_route": route}))
        self.assertFalse(direct_audio.supported(FIRMWARE, {}))

    def assert_single_write(self, shell, target):
        commands = [call.args[0] for call in shell.await_args_list]
        self.assertEqual(commands[0], READ)
        self.assertIn(GET, READ)
        self.assertNotIn(PUT, READ)
        self.assertTrue(all(command == READ for command in commands[2:]))
        change = commands[1]
        self.assertEqual(change.count(PUT), 1)
        self.assertLess(change.index(GET), change.index(PUT))
        value = 2 if target == audio.TV else 16
        self.assertRegex(change, rf"{PUT} {value}\b")
        self.assertIn(SENT, change)
        self.assertIn(STOP, change)
        self.assertNotRegex(
            "\n".join(commands),
            r"uiautomator|input (tap|keyevent)|KEYCODE_|am start|cmd hdmi_control|settings (delete|reset)",
        )
        return change

    async def test_invalid_target_never_reaches_shell(self):
        shell = AsyncMock()
        for target in (None, False, 2, 16, "TV", "ARC", "Bluetooth", f"{audio.ARC}; echo unexpected"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                await direct_audio.select_output(shell, target, self.guard)
        shell.assert_not_awaited()

    async def test_confirmed_route_is_noop(self):
        for state, target in (
            (TV, audio.TV), (ARC, audio.ARC), (EARC, audio.ARC),
        ):
            with self.subTest(state=state):
                shell = AsyncMock(return_value=state)
                self.assertEqual(await direct_audio.select_output(shell, target, self.guard), target)
                shell.assert_awaited_once_with(READ)
        self.sleep.assert_not_awaited()
        self.guard.assert_not_awaited()

    async def test_invalid_ambiguous_or_mismatched_source_blocks_changes(self):
        for state in (
            "", "null", AUTO_TV, AUTO_ARC, "mode=null\nDevices: speaker(2)", "mode=0\nDevices: speaker(2)",
            "mode=4\nDevices: hdmi_arc(40000)", "mode=2", "Devices: speaker(2)",
            "mode=2\nmode=2\nDevices: speaker(2)", "mode=2\nDevices: hdmi_arc(40000)",
            "mode=16\nDevices: speaker(2)", "mode=1\nother", "mode=16\nmSystemAudioActivated: true",
            "mode=1\nDevices: bt_a2dp", "mode=1\nDevices: speaker, hdmi_arc",
            "mode=1\nDevices: hdmi_arc(2)", f"{TV}\nDevices: hdmi_arc(40000)", f"{TV}\n{TV}",
        ):
            for target in (audio.TV, audio.ARC):
                with self.subTest(state=state, target=target):
                    shell = AsyncMock(return_value=state)
                    with self.assertRaises(ContextError):
                        await direct_audio.select_output(shell, target, self.guard)
                    shell.assert_awaited_once_with(READ)
        self.guard.assert_not_awaited()

    async def test_power_and_binding_rechecked_after_first_read(self):
        for denied in (False, None, 1, "true", ContextError("offline"), TransportError("offline")):
            with self.subTest(denied=denied):
                shell = AsyncMock(return_value=TV)

                async def guard():
                    shell.assert_awaited_once_with(READ)
                    if isinstance(denied, Exception):
                        raise denied
                    return denied

                with self.assertRaises((ContextError, TransportError)):
                    await direct_audio.select_output(shell, audio.ARC, guard)
                shell.assert_awaited_once_with(READ)

    async def test_change_in_both_directions_including_earc(self):
        for initial, target, confirmed in (
            (TV, audio.ARC, ARC), (ARC, audio.TV, TV), (EARC, audio.TV, TV),
            (TV, audio.ARC, EARC),
        ):
            with self.subTest(initial=initial, confirmed=confirmed):
                self.guard.reset_mock()
                shell = AsyncMock(side_effect=[initial, SENT, confirmed])
                self.assertEqual(await direct_audio.select_output(shell, target, self.guard), target)
                self.guard.assert_awaited_once_with()
                self.assert_single_write(shell, target)
                self.assertEqual(shell.await_count, 3)

    async def test_rejected_or_uncertain_write_never_retries(self):
        for status in (STOP, "", "Permission denied", "OK", f"{SENT}\n{STOP}", f"{SENT}\n{SENT}"):
            with self.subTest(status=status):
                shell = AsyncMock(side_effect=[ARC, status])
                with self.assertRaises(ContextError):
                    await direct_audio.select_output(shell, audio.TV, self.guard)
                self.assert_single_write(shell, audio.TV)
                self.assertEqual(shell.await_count, 2)
        self.sleep.assert_not_awaited()

    async def test_readback_retries_only_reads_and_stops_when_confirmed(self):
        for delay in (1, 2):
            with self.subTest(delay=delay):
                self.sleep.reset_mock()
                shell = AsyncMock(side_effect=[TV, SENT, *([TV] * delay), EARC])
                self.assertEqual(await direct_audio.select_output(shell, audio.ARC, self.guard), audio.ARC)
                self.assert_single_write(shell, audio.ARC)
                self.assertEqual(shell.await_count, delay + 3)
                self.assertGreaterEqual(self.sleep.await_count, delay)

    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    async def test_shell_rechecks_firmware_preference_and_route_before_write(self):
        shell = AsyncMock(side_effect=[ARC, SENT, TV])
        await direct_audio.select_output(shell, audio.TV, self.guard)
        command = self.assert_single_write(shell, audio.TV)
        # Shadow every Android command. The fake setter records its one call
        # on stderr so a rejected guard can never be mistaken for a write.
        script = (
            'getprop() { case "$1" in ro.product.device) echo "$DEVICE_NAME" ;; '
            'ro.build.version.release) echo "$ANDROID" ;; ro.software.version_id) echo "$REVISION" ;; '
            '*) echo unexpected >&2 ;; esac; }; '
            'sha256sum() { echo "$HASH"; }; '
            'dumpsys() { test "$1" = audio && cat; }; '
            'settings() { case "$*" in '
            '"get global tcl_device_out_type") echo "$MODE" ;; '
            '"put global tcl_device_out_type 2") echo requested >&2; return "$RESULT" ;; '
            '*) echo unexpected >&2; return 1 ;; esac; }; ' + command
        )
        good = dict(HASH=REFERENCE_PROFILE.jar_sha256, MODE="16", RESULT="0",
                    DEVICE_NAME="G08", ANDROID="14", REVISION=FIRMWARE)
        for changes, device, requested in (
            ({}, "hdmi_arc(40000)", True), ({"RESULT": "1"}, "hdmi_arc(40000)", True),
            ({"HASH": "a" * 64}, "hdmi_arc(40000)", False), ({"MODE": "1"}, "hdmi_arc(40000)", False),
            ({"MODE": "2"}, "hdmi_arc(40000)", False), ({"DEVICE_NAME": "other"}, "hdmi_arc(40000)", False),
            ({"ANDROID": "15"}, "hdmi_arc(40000)", False), ({"REVISION": "other"}, "hdmi_arc(40000)", False),
            ({}, "speaker(2)", False), ({}, "bt_a2dp", False),
        ):
            with self.subTest(changes=changes, route=device):
                sample = f"- STREAM_MUSIC:\n   Devices: {device}\n- STREAM_ALARM:\n   Devices: hdmi_arc(40000)\n"
                outcome = await to_thread(
                    subprocess.run, [SHELL, "-c", script], input=sample, text=True, timeout=5, capture_output=True,
                    env={**os.environ, **good, **changes}, check=True,
                )
                self.assertEqual(outcome.stdout.strip(), SENT if requested and not changes else STOP)
                self.assertEqual(outcome.stderr.strip(), "requested" if requested else "")

    async def test_preference_and_route_must_both_confirm_the_target(self):
        for reply in (
            TV, AUTO_ARC, "mode=16\nDevices: speaker(2)", "mode=16\nother",
            "mode=16\nmSystemAudioActivated: true", "mode=16\nDevices: hdmi_arc, speaker",
        ):
            with self.subTest(reply=reply):
                shell = AsyncMock(side_effect=[TV, SENT, reply, reply, reply])
                with self.assertRaises(ContextError):
                    await direct_audio.select_output(shell, audio.ARC, self.guard)
                self.assert_single_write(shell, audio.ARC)
                self.assertLessEqual(shell.await_count, 5)

    async def test_lost_adb_response_never_resends_the_change(self):
        for responses in ([ARC, TransportError("offline")], [ARC, SENT, TransportError("offline")]):
            with self.subTest(calls=len(responses)):
                shell = AsyncMock(side_effect=responses)
                with self.assertRaises((TransportError, ContextError)):
                    await direct_audio.select_output(shell, audio.TV, self.guard)
                self.assert_single_write(shell, audio.TV)
                self.assertEqual(shell.await_count, len(responses))
