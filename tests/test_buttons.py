"""Exercise opt-in buttons and the allowlisted shortcuts without Home Assistant or ADB."""

import asyncio
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from custom_components.tcl_picture_lab.context import ContextError
from custom_components.tcl_picture_lab.shortcuts import open_menu
from test_adb_recovery import CoordinatorEntityStub


MENUS = {
    "picture_menu": ("android.settings.DISPLAY_SETTINGS", "com.tcl.settings.PictureActivity"),
    "sound_menu": ("com.android.tv.action.VIEW_SOUND_SETTINGS", "com.tcl.settings.SoundActivity"),
    "cec_menu": ("com.android.tv.settings.CEC", "com.tcl.settings.channel.InputControlActivity"),
    "caption_menu": ("android.settings.CAPTIONING_SETTINGS", ".system.CaptionSetupActivity"),
}
SERVICE = """
      name=com.tcl.settings.ShowWindowService
      enabled=true exported=true directBootAware=true
      permission=null
"""
SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


class ShortcutButtonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        modules = {
            "homeassistant.components.button": SimpleNamespace(ButtonEntity=object),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(
                CoordinatorEntity=CoordinatorEntityStub,
            ),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.platform = importlib.import_module("custom_components.tcl_picture_lab.button")
        self.coordinator = SimpleNamespace(
            device_info={}, writes_enabled=True,
            extra_available=Mock(return_value=True), async_run_extra=AsyncMock(),
        )
        self.entry = SimpleNamespace(entry_id="test_entry", runtime_data=self.coordinator)

    async def test_read_only_registers_no_buttons(self):
        self.coordinator.writes_enabled = False
        add = Mock()
        await self.platform.async_setup_entry(None, self.entry, add)
        add.assert_not_called()
        self.coordinator.async_run_extra.assert_not_awaited()

    async def test_buttons_delegate_availability_and_press(self):
        entities = []
        await self.platform.async_setup_entry(None, self.entry, entities.extend)
        self.assertCountEqual([entity.key for entity in entities],
                              [*MENUS, "audio_only", "equalizer_menu", "advanced_sound_menu"])
        self.coordinator.async_run_extra.assert_not_awaited()
        for entity in entities:
            with self.subTest(key=entity.key):
                self.assertEqual(entity._attr_unique_id, f"test_entry_{entity.key}")
                self.assertIs(entity._attr_device_info, self.coordinator.device_info)
                self.assertTrue(entity._attr_name)
                self.assertTrue(entity._attr_icon.startswith("mdi:"))
                self.assertTrue(entity.available)
                self.coordinator.extra_available.assert_called_with(entity.key)
                await entity.async_press()
        self.assertEqual(self.coordinator.async_run_extra.await_args_list, [call(e.key) for e in entities])
        self.coordinator.extra_available.side_effect = lambda key: key != "audio_only"
        for entity in entities:
            self.assertIs(entity.available, entity.key != "audio_only")
        with patch.object(CoordinatorEntityStub, "available", False):
            self.assertFalse(any(entity.available for entity in entities))


class ShortcutTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_activity_and_intent_for_each_menu(self):
        for key, (action, activity) in MENUS.items():
            with self.subTest(key=key):
                shell = AsyncMock(return_value="Status: ok\r\n")
                await open_menu(shell, key)
                shell.assert_awaited_once()
                self.assertTrue(shell.await_args.args[0].startswith(
                    f"am start -W --user current -a {action} -n com.android.tv.settings/{activity} "
                ))

    async def test_no_navigation_or_arbitrary_input(self):
        shell = AsyncMock()
        for key in ("equalizer_menu", "other", "picture_menu; echo ok"):
            with self.assertRaises(ValueError):
                await open_menu(shell, key)
        shell.assert_not_awaited()

    async def test_unconfirmed_launch_fails(self):
        for response in ("", "failed", "Status: timeout", "Status: ok\nStatus: error"):
            shell = AsyncMock(return_value=response)
            with self.assertRaises(ContextError):
                await open_menu(shell, "sound_menu")
            shell.assert_awaited_once()

    async def test_invalid_audio_service_prevents_request(self):
        for response in (
            "", "unavailable", SERVICE + SERVICE,
            SERVICE.replace("ShowWindowService", "OtherService"),
            SERVICE.replace("enabled=true", "enabled=false"),
            SERVICE.replace("exported=true", "exported=false"),
            SERVICE.replace("permission=null", "permission=android.permission.WRITE_SETTINGS"),
            SERVICE.replace("permission=null", ""),
        ):
            with self.subTest(response=response):
                shell = AsyncMock(return_value=response)
                with self.assertRaises(ContextError):
                    await open_menu(shell, "audio_only")
                shell.assert_awaited_once()
                self.assertIn("cmd package query-services", shell.await_args.args[0])
                self.assertNotIn("am startservice", shell.await_args.args[0])

    async def test_audio_request_is_not_panel_state(self):
        shell = AsyncMock(side_effect=[SERVICE, "TCL_AUDIO_REQUESTED"])
        self.assertIsNone(await open_menu(shell, "audio_only"))
        query, request = [args.args[0] for args in shell.await_args_list]
        self.assertIn("-a com.tcl.settings.SHOW_WINDOW -p com.android.tv.settings", query)
        self.assertIn(
            "am startservice --user current -n com.android.tv.settings/com.tcl.settings.ShowWindowService "
            "-a com.tcl.settings.SHOW_WINDOW --es Type AudioOnly",
            request,
        )
        for response in ("failed", "Starting service: Intent", "TCL_AUDIO_REQUESTED\nError"):
            with self.assertRaises(ContextError):
                await open_menu(AsyncMock(side_effect=[SERVICE, response]), "audio_only")

    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    async def test_audio_shell_rejects_error_even_after_starting_line(self):
        # Replace Android commands with shell functions. The action is never sent.
        async def shell(command):
            script = (
                "cmd() { cat; }; "
                f"am() {{ echo 'Starting service: Intent {{ ... }}'; {result}; }}; "
                + command
            )
            response = await asyncio.to_thread(
                subprocess.run, [SHELL, "-c", script], input=SERVICE, text=True,
                capture_output=True, check=True, timeout=5,
            )
            return response.stdout

        result = "return 0"
        await open_menu(shell, "audio_only")
        for result in ("return 1", "echo 'Error: Permission denied' >&2"):
            with self.assertRaises(ContextError):
                await open_menu(shell, "audio_only")
