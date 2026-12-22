"""Run the actual settings-window shell guards against simulated Android focus changes."""

import subprocess
import unittest
from unittest.mock import AsyncMock

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.menu_session import SettingsSession, close_command, start_when_free
from custom_components.tcl_picture_lab.transport import TransportError
from test_audio import SHELL


PLAYER = "mCurrentFocus=Window{a4 u0 com.example.player/.PlaybackActivity}"
OVERLAY = "mCurrentFocus=Window{ab12 u0 com.android.tv.settings/com.tcl.settings.SoundActivity}"
POPUP = "mCurrentFocus=Window{cd34 u0 PopupWindow:ace}"
UNKNOWN = "mCurrentFocus=null"
CLOSE = close_command({"ab12", "cd34"})
ESCAPE = "keyevent KEYCODE_ESCAPE"
BACK = "keyevent KEYCODE_BACK"


@unittest.skipUnless(SHELL, "Requires a local POSIX shell")
class MenuShellTests(unittest.TestCase):
    def simulate(self, command, *focus, fail=False):
        # One stdin record per dumpsys, including the final state check. Android
        # input is a function that logs the key in stdout instead of sending it.
        script = (
            'dumpsys() { test "$*" = "window displays" || exit 1; '
            r'IFS= read -r record && printf "%b\n" "$record"; }; '
            'sleep() { :; }; '
            f'input() {{ echo "$*"; return {int(fail)}; }}; '
            + command
        )
        result = subprocess.run(
            [SHELL, "-c", script], input="\n".join(focus) + "\n",
            text=True, capture_output=True, check=True, timeout=5,
        )
        self.assertEqual(result.stderr, "")
        return result.stdout.splitlines()

    def test_launch_only_from_unambiguous_outside_window(self):
        start = start_when_free("echo launched")
        self.assertEqual(self.simulate(start, PLAYER), ["launched"])
        for focus in (OVERLAY, POPUP, UNKNOWN, "", PLAYER + r"\n" + OVERLAY):
            with self.subTest(focus=focus):
                self.assertEqual(self.simulate(start, focus), ["TCL_MENU_BUSY"])

    def test_popup_and_underlying_overlay_are_dismissed_then_stop_at_player(self):
        self.assertEqual(self.simulate(CLOSE, POPUP, OVERLAY, PLAYER, PLAYER),
                         [ESCAPE, BACK, "TCL_MENU_CLOSED"])

    def test_no_back_when_player_has_already_resumed(self):
        self.assertEqual(self.simulate(CLOSE, PLAYER, PLAYER), ["TCL_MENU_CLOSED"])
        self.assertEqual(self.simulate(CLOSE, POPUP, PLAYER, PLAYER), [ESCAPE, "TCL_MENU_CLOSED"])

    def test_no_back_after_focus_moves_to_unknown_or_untracked_window(self):
        for focus in (
            UNKNOWN, OVERLAY.replace("ab12", "beef"), POPUP.replace("cd34", "dead"),
            OVERLAY.replace("ab12", "bad-token"), POPUP + r"\n" + PLAYER,
        ):
            with self.subTest(focus=focus):
                self.assertEqual(self.simulate(CLOSE, POPUP, focus, focus),
                                 [ESCAPE, "TCL_MENU_UNCONFIRMED"])

    def test_failed_input_and_stuck_overlay_have_bounded_cleanup(self):
        self.assertEqual(self.simulate(CLOSE, OVERLAY, OVERLAY, fail=True),
                         [ESCAPE, "TCL_MENU_UNCONFIRMED"])
        self.assertEqual(self.simulate(CLOSE, *([OVERLAY] * 6)),
                         [ESCAPE, BACK, ESCAPE, BACK, ESCAPE, "TCL_MENU_UNCONFIRMED"])


class MenuSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_tokens_cannot_reach_the_shell(self):
        shell = AsyncMock()
        async with SettingsSession(shell) as session:
            for token in ("", "ab12|*", "not-hex", "a" * 17):
                with self.assertRaises(ContextError):
                    session.remember(token)
        shell.assert_not_awaited()

    async def test_unconfirmed_cleanup_is_reported_without_masking_an_earlier_failure(self):
        shell = AsyncMock(return_value="TCL_MENU_UNCONFIRMED")
        with self.assertRaises(ContextError):
            async with SettingsSession(shell) as session:
                session.remember("ab12")
                session.remember("cd34")
        shell.assert_awaited_once_with(CLOSE)

        shell = AsyncMock(side_effect=TransportError("offline"))
        with self.assertRaisesRegex(ContextError, "original"):
            async with SettingsSession(shell) as session:
                session.remember("ab12")
                raise ContextError("original")
        shell.assert_awaited_once_with(close_command({"ab12"}))
