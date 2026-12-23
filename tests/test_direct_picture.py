"""Exercise direct picture mode guards and the real shell batch offline."""

from asyncio import to_thread
from dataclasses import replace
import os
import subprocess
import unittest
from unittest.mock import AsyncMock

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.direct_picture import set_mode, supported
from custom_components.tcl_picture_lab.protocol import DisplayError, REFERENCE_PROFILE, SETTINGS, UnsupportedFirmware
from custom_components.tcl_picture_lab.source_probe import (
    INPUT_PROPERTY, POWER_COMMAND, PictureObservation, SourceObservation, SourceProbe,
)
from custom_components.tcl_picture_lab.transport import TransportError
from test_protocol import parcel
from test_source_probe import SHELL, controller, logical, power


FIRMWARE = "V8-T653T01-LF1V632"
SERVICE = "com.tcl.tvinput/.TvPassThroughService/"
RAW = SERVICE + "HW17"
SOURCE = SourceObservation(RAW, "HDMI3", "dolby_vision")
EXPECTED = PictureObservation(SOURCE, 51)
MAIN = "Display: mDisplayId=0\n  mCurrentFocus=Window{ab12 u0 com.tcl.tv/com.tcl.tv.TVActivity}"
VIRTUAL = "Display: mDisplayId=2\n  mCurrentFocus=null"
SCREEN = power([logical(0, "INTERNAL")], [controller(0)])
SETTER = "service call tcl_tv_display 26 i32 0 i32 46 i32 2 i32 2"


def reply(before=51, after=46, status=1):
    return "\n".join((parcel(before), parcel(status), parcel(after), "TCL_MODE_END"))


class DirectPictureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.probe = AsyncMock()
        self.probe.observe_source.return_value = SOURCE
        self.probe.screen_on.return_value = True

    async def test_five_calls_with_source_and_power_bracketing_a_single_batch(self):
        shell = AsyncMock(side_effect=[RAW, SCREEN, reply(), RAW, SCREEN])
        probe = SourceProbe(shell, {"HW17": "HDMI3"}, AsyncMock(return_value="dolby_vision"))
        self.assertEqual(await set_mode(shell, probe, EXPECTED, 46), 46)
        calls = [c.args[0] for c in shell.await_args_list]
        self.assertEqual(calls[:2], [INPUT_PROPERTY, POWER_COMMAND])
        self.assertEqual(calls[3:], [INPUT_PROPERTY, POWER_COMMAND])
        self.assertEqual(calls[2].count(SETTER), 1)
        self.assertLess(len(calls[2].encode()), 4000)
        self.assertNotRegex(calls[2], r"am start|uiautomator|input (keyevent|tap)")
        self.assertFalse(SETTINGS["picture_mode"].writable)

    async def test_exact_firmware_input_and_mode_family_are_required(self):
        self.assertTrue(supported(FIRMWARE, EXPECTED))
        self.assertTrue(supported(FIRMWARE, replace(
            EXPECTED, input=replace(SOURCE, raw_input=SERVICE + "HDMI300008", signal="unknown"))))
        self.assertFalse(supported("other", EXPECTED))
        invalid = [
            replace(EXPECTED, picture_mode=mode) for mode in (0, None, 51.0, False, 60)
        ]
        for raw in (None, "HW17", "APP", RAW + "'; echo bad", RAW + "\n", RAW + "١", SERVICE + "HDMI3"):
            invalid.append(replace(EXPECTED, input=replace(SOURCE, raw_input=raw)))
        for signal in ("sdr", "hdr10", "hlg"):
            invalid.append(replace(EXPECTED, input=replace(SOURCE, signal=signal)))
        invalid.append(replace(EXPECTED, input=replace(SOURCE, source="apps", app="example.video")))
        shell = AsyncMock()
        for observation in invalid:
            with self.subTest(observation=observation):
                self.assertFalse(supported(FIRMWARE, observation))
                with self.assertRaises(ContextError):
                    await set_mode(shell, self.probe, observation, 46)
        for code in (None, False, 5, 60, 16, "46", 46.0):
            with self.assertRaises(ValueError):
                await set_mode(shell, self.probe, EXPECTED, code)
        shell.assert_not_awaited()

    async def test_context_and_power_before_and_after_sending(self):
        for after in (False, True):
            for key, valid, invalid in (
                ("observe_source", SOURCE, replace(SOURCE, raw_input=SERVICE + "HW16")),
                ("observe_source", SOURCE, replace(SOURCE, signal="hdr10")),
                ("screen_on", True, False),
            ):
                with self.subTest(after=after, key=key, invalid=invalid):
                    shell = AsyncMock(return_value=reply())
                    check = getattr(self.probe, key)
                    check.side_effect = [valid, invalid] if after else [invalid]
                    with self.assertRaises(ContextError):
                        await set_mode(shell, self.probe, EXPECTED, 46)
                    self.assertEqual(shell.await_count, int(after))
                    check.side_effect = None

    async def test_uncertain_or_incomplete_result_never_retries(self):
        for response in (
            "", reply(before=47), reply(after=51), reply(status=0), reply() + "\nTCL_MODE_END",
            reply().removesuffix("TCL_MODE_END"), reply().replace(parcel(1), "TCL_NO_CHANGE"),
            reply().replace(parcel(1), parcel(1, 1)), reply().replace(parcel(46), parcel(46, 1)),
            reply().replace(parcel(1), "Result: Parcel(00000000 00000001 00000000)"),
            reply().replace(parcel(46), "Result: Parcel(00000000 0000002e   '....3...')"),
            TransportError("offline"),
        ):
            with self.subTest(response=response):
                shell = AsyncMock(side_effect=[response])
                with self.assertRaises((ContextError, DisplayError, TransportError)):
                    await set_mode(shell, self.probe, EXPECTED, 46)
                shell.assert_awaited_once()


# All Android commands are replaced. Log actual setter arguments separately,
# including any accidental attempt made before a rejected precondition.
_STUB = r"""
sent=0
getprop() {
    case "$1" in
        ro.product.device) echo "$MODEL" ;;
        ro.build.version.release) echo "$ANDROID" ;;
        ro.software.version_id) echo "$VERSION_ID" ;;
        ro.build.fingerprint) echo "$FINGERPRINT" ;;
        sys.tcl.inputid) if [ "$sent" = 1 ]; then echo "$FINAL_INPUT"; else echo "$RAW_INPUT"; fi ;;
        *) echo unexpected >&2; return 1 ;;
    esac
}
sha256sum() { printf '%s  %s\n' "$DIGEST" "$1"; }
dumpsys() {
    test "$*" = "window displays" || return 1
    if [ "$sent" = 1 ]; then echo "$FINAL_FOCUS"; else echo "$MAIN_FOCUS"; fi
}
service() {
    case "$*" in
        "call tcl_tv_display 27")
            if [ "$sent" = 1 ]; then echo "$FINAL_MODE"; else echo "$INITIAL_MODE"; fi ;;
        "call tcl_tv_display 26 "*)
            echo "service $*" >&2
            sent=1
            echo "$ACK" ;;
        *) echo unexpected >&2; return 1 ;;
    esac
}
"""


@unittest.skipUnless(SHELL, "Requires a local POSIX shell")
class DirectPictureShellTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.probe = AsyncMock()
        self.probe.observe_source.return_value = SOURCE
        self.probe.screen_on.return_value = True
        self.env = dict(os.environ, MODEL="G08", ANDROID="14", VERSION_ID=FIRMWARE, FINGERPRINT="example",
                        DIGEST=REFERENCE_PROFILE.jar_sha256, RAW_INPUT=RAW, FINAL_INPUT=RAW,
                        MAIN_FOCUS=VIRTUAL + "\n" + MAIN, FINAL_FOCUS=MAIN + "\n" + VIRTUAL,
                        INITIAL_MODE="Result: Parcel(\t00000000 00000033   '....3...')",
                        FINAL_MODE=parcel(46), ACK=parcel(1))
        self.writes = []

    async def run_batch(self, before=51, target=46, **changes):
        self.writes.clear()

        async def shell(command):
            result = await to_thread(
                subprocess.run, [SHELL, "-c", _STUB + command], env={**self.env, **changes},
                text=True, capture_output=True, timeout=6, check=True,
            )
            self.writes.extend(result.stderr.splitlines())
            return result.stdout

        return await set_mode(shell, self.probe, replace(EXPECTED, picture_mode=before), target)

    async def test_real_script_uses_exact_arguments_and_handles_noop(self):
        self.assertEqual(await self.run_batch(), 46)
        self.assertEqual(self.writes, [SETTER])
        self.assertEqual(await self.run_batch(target=51), 51)
        self.assertEqual(self.writes, [])
        for mode, initial in (
            (46, parcel(46)), (47, "Result: Parcel(00000000 0000002f   '..../...')"),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(await self.run_batch(mode, 51, INITIAL_MODE=initial, FINAL_MODE=parcel(51)), 51)
                self.assertEqual(self.writes, [SETTER.replace("i32 46", "i32 51")])

    async def test_unverified_device_never_writes(self):
        for changes in (
            {"MODEL": "other"}, {"ANDROID": "15"}, {"VERSION_ID": FIRMWARE + "a"},
            {"FINGERPRINT": ""}, {"DIGEST": "f" * 64}, {"DIGEST": REFERENCE_PROFILE.jar_sha256 + "x"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(UnsupportedFirmware):
                    await self.run_batch(**changes)
                self.assertEqual(self.writes, [])

    async def test_initial_mode_focus_and_input_must_match_before_write(self):
        for changes in (
            {"RAW_INPUT": SERVICE + "HW16"}, {"MAIN_FOCUS": VIRTUAL}, {"MAIN_FOCUS": MAIN + "\n" + MAIN},
            {"MAIN_FOCUS": MAIN.replace("com.tcl.tv/", "com.example/")},
            {"INITIAL_MODE": parcel(47)}, {"INITIAL_MODE": parcel(51, 1)},
            {"INITIAL_MODE": "Result: Parcel(00000000 00000033 00000000)"},
            {"INITIAL_MODE": "Result: Parcel(00000000 00000033   '..../...')"},
            {"INITIAL_MODE": parcel(51) + "\n" + parcel(51)}, {"INITIAL_MODE": "error"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ContextError):
                    await self.run_batch(**changes)
                self.assertEqual(self.writes, [])

    async def test_bad_ack_readback_or_focus_after_writing_does_not_retry(self):
        for changes in (
            {"ACK": parcel(0)}, {"ACK": parcel(1, 1)}, {"FINAL_MODE": parcel(51)},
            {"FINAL_INPUT": SERVICE + "HW16"}, {"FINAL_FOCUS": VIRTUAL},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(DisplayError):
                    await self.run_batch(**changes)
                self.assertEqual(self.writes, [SETTER])
