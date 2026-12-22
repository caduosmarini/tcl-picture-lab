"""Exercise TCL audio observations and menu navigation with a simulated ADB shell."""

import importlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from custom_components.tcl_picture_lab import audio
from custom_components.tcl_picture_lab.audio import (
    ARC, AUDIO_COMMAND, ROUTE_COMMAND, TV, open_equalizer, parse_audio, parse_route, select_output,
)
from custom_components.tcl_picture_lab.context import ContextError
from test_adb_recovery import CoordinatorEntityStub
from test_coordinator import HAError


ROUTE = {TV: "Devices: speaker(2)", ARC: "Devices: hdmi_earc(40001)"}
LABEL = {TV: "Alto-falante interno", ARC: "HDMI ARC/eARC"}
POSITION = {TV: 330, ARC: 430}
TEXT_ID = "tv_element_item_progress_left_text"
CEC = "mSystemAudioActivated: true\nmArcEstablished: true"
CENTER = "input keyevent KEYCODE_DPAD_CENTER"
SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


def node(label, kind, y, *flags):
    attrs = "".join(f' {flag}="true"' for flag in flags)
    return (
        f'node text="{label}" id="{kind}" enabled="true"{attrs} '
        f'bounds="[70,{y - 20}][486,{y + 20}]" /'
    )


def page(*rows, window="ab12"):
    return "\n".join(("accepted", f"window={window}", *rows, f"end={window}"))


def selector(original, focus, *, selected=None, checked=None):
    """The checked output remains the original until the focused choice is confirmed."""
    rows = [node("Saída de áudio", "popview_title", 110)]
    for key, y in POSITION.items():
        flags = ("selected",) if (selected or focus) == key else ()
        rows.append(node(LABEL[key], TEXT_ID, y, *flags))
        rows.append(node("", "singleselect", y, *(("focused",) if focus == key else ())))
        rows.append(node("", "radio_button", y, *(("checked",) if (checked or original) == key else ())))
    return page(*rows)


def start(original):
    return [
        ROUTE[original],
        page(node("Tela e som", "title", 150)),
        page(node("Configurações de saída de áudio", "title", 260)),
        page(node("Saída de áudio", "title", 200)),
    ]


def commands(shell):
    return [item.args[0] for item in shell.await_args_list if "TCL_MENU_CLOSED" not in item.args[0]]


def menu_shell(responses, cleanup="TCL_MENU_CLOSED"):
    replies = iter(responses)

    async def reply(command):
        if "TCL_MENU_CLOSED" in command:
            return cleanup
        return next(replies)

    return AsyncMock(side_effect=reply)


class AudioReadingTests(unittest.TestCase):
    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    def test_shell_filter_keeps_music_only_even_if_its_devices_line_is_missing(self):
        # A route from the alarm or voice stream must never authorize a menu change.
        script = (
            "dumpsys() { cat; }; "
            "settings() { echo unrelated=ignored; echo tcl_sys_audio_balance=-7; }; "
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
            self.assertEqual(parse_audio(result.stdout), {"audio_route": expected, "balance": -7})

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


class AudioMenuTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(audio, "asyncio", SimpleNamespace(sleep=AsyncMock())))

    async def test_opt_in_both_directions_with_touch_mode_and_delayed_readback(self):
        modules = {
            "homeassistant.helpers.update_coordinator": SimpleNamespace(CoordinatorEntity=CoordinatorEntityStub),
            "homeassistant.components.select": SimpleNamespace(SelectEntity=object),
            "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=HAError),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        platform = importlib.import_module("custom_components.tcl_picture_lab.extra_entities")
        for original, target, direction in ((TV, ARC, "DOWN"), (ARC, TV, "UP")):
            with self.subTest(original=original, target=target):
                shell = menu_shell([
                    *start(original), selector(original, None), selector(original, original),
                    selector(original, target), ROUTE[original], "accepted", "other", ROUTE[target],
                ])

                async def run(key, value):
                    self.assertEqual(key, "audio_route")
                    coordinator.data["extras"][key] = await select_output(shell, value)

                coordinator = SimpleNamespace(
                    device_info={}, data={"extras": {"audio_route": original}},
                    writes_enabled=False, async_run_extra=run,
                    extra_available=lambda key: coordinator.writes_enabled,
                )
                self.assertEqual(platform.selects(coordinator, "entry"), [])
                coordinator.writes_enabled = True
                entity = next(e for e in platform.selects(coordinator, "entry") if e.key == "audio_route")
                self.assertEqual(entity.current_option, original)
                coordinator.writes_enabled = False
                with self.assertRaises(HAError):
                    await entity.async_select_option(target)
                shell.assert_not_awaited()
                coordinator.writes_enabled = True
                await entity.async_select_option(target)
                self.assertEqual(entity.current_option, target)
                sent = commands(shell)
                self.assertIn(".MainSettings", sent[1])
                self.assertIn("TCL_MENU_BUSY", sent[1])
                dismiss = [c.args[0] for c in shell.await_args_list if "TCL_MENU_CLOSED" in c.args[0]]
                self.assertEqual(len(dismiss), 1)
                self.assertIn("owned:ab12)", dismiss[0])
                self.assertEqual(sum("input tap" in cmd for cmd in sent), 3)
                self.assertEqual(sum(f"KEYCODE_DPAD_{direction}" in cmd for cmd in sent), 2)
                self.assertTrue(all("ab12" in cmd for cmd in sent if "input " in cmd))
                self.assertEqual(sent[-4], ROUTE_COMMAND)
                self.assertIn(CENTER, sent[-3])
                self.assertIn("uiautomator dump", sent[-3])
                self.assertIn("sha256sum", sent[-3])
                self.assertEqual(sent[-2:], [ROUTE_COMMAND, ROUTE_COMMAND])

    async def test_noop_and_invalid_targets_never_open_a_menu(self):
        for target in (TV, ARC):
            shell = AsyncMock(return_value=ROUTE[target])
            self.assertEqual(await select_output(shell, target), target)
            shell.assert_awaited_once_with(ROUTE_COMMAND)
        shell = AsyncMock()
        for invalid in (None, "HDMI", "ARC", "TV; echo ok"):
            with self.assertRaises(ValueError):
                await select_output(shell, invalid)
        shell.assert_not_awaited()

    async def test_cec_or_ambiguous_stream_cannot_authorize_navigation(self):
        for response in (CEC, "other", f"{ROUTE[TV]}\n{ROUTE[ARC]}"):
            shell = AsyncMock(return_value=response)
            with self.assertRaises(ContextError):
                await select_output(shell, ARC)
            shell.assert_awaited_once_with(ROUTE_COMMAND)

    async def test_invalid_window_or_menu_stops_before_input(self):
        row = node("Tela e som", "title", 150)
        for response in (
            "failed", "accepted\nno_menu", page(row).replace("end=ab12", "end=cc14"),
            page(row, row), page(row.replace('enabled="true"', 'enabled="false"')),
            page(row.replace("[70,130]", "[490,130]")), page(node("Som", "title", 150)),
        ):
            with self.subTest(response=response):
                shell = menu_shell([ROUTE[TV], response])
                with self.assertRaises(ContextError):
                    await select_output(shell, ARC)
                self.assertFalse(any("input " in cmd for cmd in commands(shell)))

    async def test_center_requires_unique_target_focus_selection_and_original_radio(self):
        valid = selector(TV, ARC)
        for invalid in (
            valid.replace(LABEL[ARC], "Outro"),
            valid.replace("end=", node(LABEL[ARC], TEXT_ID, 525) + "\nend="),
            valid.replace("end=", node("", "singleselect", 330, "focused") + "\nend="),
            valid.replace("end=", node("", "radio_button", 430, "checked") + "\nend="),
            valid.replace(node(LABEL[TV], TEXT_ID, 330), node(LABEL[TV], TEXT_ID, 330, "selected")),
            valid.replace("[70,410][486,450]", "[70,310][486,350]"),
            valid.replace(' selected="true"', ""), valid.replace(' checked="true"', ""),
            selector(TV, ARC, checked=ARC), selector(TV, ARC, selected=TV),
        ):
            with self.subTest(invalid=invalid):
                shell = menu_shell([*start(TV), selector(TV, TV), invalid])
                with self.assertRaises(ContextError):
                    await select_output(shell, ARC)
                self.assertFalse(any(CENTER in cmd for cmd in commands(shell)))

    async def test_stuck_focus_or_route_changed_before_confirmation(self):
        for responses in (
            [selector(TV, TV)] * 4,
            [selector(TV, ARC), ROUTE[ARC]],
            [selector(TV, ARC), CEC],
        ):
            shell = menu_shell([*start(TV), *responses])
            with self.assertRaises(ContextError):
                await select_output(shell, ARC)
            self.assertFalse(any(CENTER in cmd for cmd in commands(shell)))

    async def test_refused_center_and_missing_readback_do_not_report_success(self):
        for responses in (["failed"], ["accepted", CEC, ROUTE[TV], "other"]):
            shell = menu_shell([*start(TV), selector(TV, ARC), ROUTE[TV], *responses])
            with self.assertRaises(ContextError):
                await select_output(shell, ARC)
            sent = commands(shell)
            [confirmation] = [index for index, cmd in enumerate(sent) if CENTER in cmd]
            self.assertEqual(sent[confirmation + 1:], [ROUTE_COMMAND] * (len(responses) - 1))

    async def test_error_cleanup_for_our_windows_only(self):
        shell = menu_shell([ROUTE[TV], "TCL_MENU_BUSY"])
        with self.assertRaises(ContextError):
            await select_output(shell, ARC)
        self.assertEqual(shell.await_count, 2)
        shell = menu_shell([*start(TV), page(window="caf3")])
        with self.assertRaises(ContextError):
            await select_output(shell, ARC)
        self.assertIn("owned:ab12|owned:caf3)", shell.await_args.args[0])
        shell = menu_shell([*start(TV), selector(TV, ARC), ROUTE[TV], "accepted"], "TCL_MENU_UNCONFIRMED")
        with self.assertRaisesRegex(ContextError, "fechamento"):
            await select_output(shell, ARC)

    async def test_equalizer_requires_sound_heading_unique_link_and_open_panel(self):
        heading = node("Som", "page_title", 100)
        link = node("Equalizador", "title", 310)
        main = page(heading, link)
        shell = AsyncMock(side_effect=[main, page(node("Equalizador", "popview_title", 100))])
        await open_equalizer(shell)
        self.assertIn("com.tcl.settings.SoundActivity", commands(shell)[0])
        self.assertIn("input tap 278 310", commands(shell)[1])
        for responses in ([page(link)], [page(heading, link, link)], [main, main]):
            with self.assertRaises(ContextError):
                await open_equalizer(menu_shell(responses))

    async def test_manual_advanced_panel_only_stays_open_after_confirmation(self):
        heading = node("Som", "page_title", 100)
        link = node("Outros ajustes", "title", 310)
        opened = menu_shell([page(heading, link), page(node("Outros ajustes", "page_title", 100))])
        await audio.open_advanced_sound(opened)
        self.assertEqual(opened.await_count, 2)
        failed = menu_shell([page(heading, link), page(heading, link)])
        with self.assertRaises(ContextError):
            await audio.open_advanced_sound(failed)
        self.assertIn("TCL_MENU_CLOSED", failed.await_args.args[0])
