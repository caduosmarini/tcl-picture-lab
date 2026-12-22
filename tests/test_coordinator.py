"""Exercise the real coordinator and controller with a simulated HA runtime and TV."""

import importlib
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from custom_components.tcl_picture_lab.context import VideoContext
from custom_components.tcl_picture_lab.protocol import PictureController
from custom_components.tcl_picture_lab.sleep_timer import READ_TIMER
from custom_components.tcl_picture_lab.source_probe import HDMI_COMMAND, INPUT_PROPERTY, POWER_COMMAND, SourceProbe
from test_protocol import FakeShell


class HAError(Exception):
    pass


class CoordinatorStub:
    def __init__(self, hass, *args, **kwargs):
        self.hass = hass
        self.data = None

    def async_set_updated_data(self, data):
        self.data = data

    def async_update_listeners(self):
        pass


class StoreStub:
    def __init__(self, hass, version, key):
        self.storage = hass.storage
        self.key = key

    async def async_load(self):
        return self.storage.get(self.key)

    async def async_save(self, data):
        self.storage[self.key] = data


def load_coordinator():
    stubs = {
        "homeassistant": ModuleType("homeassistant"),
        "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=HAError),
        "homeassistant.helpers": ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.device_registry": SimpleNamespace(DeviceInfo=dict),
        "homeassistant.helpers.storage": SimpleNamespace(Store=StoreStub),
        "homeassistant.helpers.update_coordinator": SimpleNamespace(DataUpdateCoordinator=CoordinatorStub),
    }
    with patch.dict(sys.modules, stubs):
        return importlib.import_module("custom_components.tcl_picture_lab.coordinator").PictureCoordinator


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tv = FakeShell()
        self.raw = "HW15"
        self.signal = "sdr"
        self.screen_on = True
        self.sleep_ms = 1139000
        self.sleep_changes = []
        self.hass = SimpleNamespace(states={"media_player.test_adb": SimpleNamespace(state="idle")}, storage={})
        self.entry = SimpleNamespace(entry_id="test")
        self.entity_id = "media_player.test_adb"

        async def shell(command):
            if command == READ_TIMER:
                return (
                    f"0\n{self.sleep_ms}\n600000\nAttentive timeout: -1 ms\n"
                    f"Sleep timeout: {self.sleep_ms} ms\nScreen off timeout: 600000 ms\n0"
                )
            if " put secure sleep_timeout " in command:
                self.sleep_changes.append(command)
                self.sleep_ms = int(command.split(" put secure sleep_timeout ")[1].split()[0])
                return "TCL_TIMER_OK"
            if command == POWER_COMMAND:
                if not self.screen_on:
                    return "mWakefulness=Asleep\nmScreenState=OFF"
                return (
                    "mWakefulness=Awake\nmWakefulnessChanging=false\n"
                    "Display Power Controllers: size=1\nmScreenState=ON\nmScreenReady=true"
                )
            if command == INPUT_PROPERTY:
                return self.raw
            if command == HDMI_COMMAND:
                return f"{self.raw}\n{self.raw}"
            return await self.tv(command)

        async def signal_provider(source, raw):
            return self.signal

        self.controller = PictureController(shell)
        self.probe = SourceProbe(shell, {"HW15": "HDMI1", "HW16": "HDMI2"}, signal_provider)
        self.coordinator_class = load_coordinator()
        self.coordinator = self.coordinator_class(self.hass, self.controller, True, lambda: self.entity_id, self.entry, self.probe)
        await self.refresh()

    async def refresh(self):
        self.coordinator.async_set_updated_data(await self.coordinator._async_update_data())

    def setter_calls(self):
        return [command for command in self.tv.commands if command.startswith("service call tcl_tv_display 100 ")]

    async def test_sleep_timeout_confirmed_separately_from_picture_presets(self):
        self.signal = "unknown"
        await self.refresh()
        self.assertTrue(self.coordinator.sleep_available)
        await self.coordinator.async_set_sleep_timeout(1800)
        self.assertEqual(self.coordinator.data["sleep_timer"].seconds, 1800)
        self.assertEqual(self.sleep_ms, 1800000)
        await self.coordinator.async_set_sleep_timeout(1800)
        self.assertEqual(len(self.sleep_changes), 1)
        self.assertEqual(self.setter_calls(), [])

    async def test_sleep_timeout_rechecks_authentication_and_new_values(self):
        for cause in ("disabled", "asleep", "firmware", "changed", "unlinked"):
            with self.subTest(cause=cause):
                self.coordinator.writes_enabled = cause != "disabled"
                self.screen_on = cause != "asleep"
                self.tv.sha = "a" * 64 if cause == "firmware" else self.controller.profile.jar_sha256
                self.sleep_ms = 1200000 if cause == "changed" else 1139000
                if cause == "unlinked":
                    self.entity_id = None
                with self.assertRaises(HAError):
                    await self.coordinator.async_set_sleep_timeout(1800)
                self.tv.sha = self.controller.profile.jar_sha256
                self.sleep_ms = 1139000
                await self.refresh()
        self.assertFalse(self.sleep_changes)

    async def test_unsupported_sleep_timer_preserves_picture_readings(self):
        self.sleep_ms = -1
        await self.refresh()
        self.assertFalse(self.coordinator.sleep_available)
        self.assertTrue(self.coordinator.direct_available)
        self.assertEqual(len(self.coordinator.data["values"]), 10)

    async def test_unlinked_and_off_diagnostics_recover_without_writes(self):
        self.tv.commands.clear()
        self.entity_id = None
        await self.refresh()
        self.assertEqual(self.coordinator.data["status"], "adb_entity_not_linked")
        self.assertEqual(self.tv.commands, [])
        self.entity_id = "media_player.renamed_adb"
        await self.refresh()
        self.assertEqual(self.coordinator.data["status"], "adb_state_missing")
        self.hass.states[self.entity_id] = SimpleNamespace(state="off")
        self.screen_on = False
        await self.refresh()
        self.assertEqual(self.coordinator.data["status"], "adb_off")
        self.assertEqual(self.tv.commands, [])
        self.assertFalse(self.coordinator.direct_available)
        self.hass.states[self.entity_id].state = "playing"
        self.screen_on = True
        self.probe.input_map.clear()
        await self.refresh()
        self.assertEqual(self.coordinator.data["status"], "context_incomplete")
        self.assertEqual(self.coordinator.data["adb_entity_id"], self.entity_id)
        self.assertEqual(self.coordinator.data["adb_entity_state"], "playing")
        self.assertEqual(self.coordinator.observation.input.raw_input, "HW15")
        self.assertTrue(self.coordinator.data["values"])
        self.assertFalse(self.coordinator.direct_available)
        self.assertEqual(self.setter_calls(), [])

    async def test_off_with_live_screen_requires_fresh_evidence_for_writes(self):
        self.hass.states[self.entity_id].state = "off"
        await self.refresh()
        self.assertTrue(self.coordinator.data["screen_confirmed_on"])
        self.assertTrue(self.coordinator.direct_available)
        await self.coordinator.async_set_picture_value("backlight", 45)
        self.assertEqual(self.tv.values["backlight"], 45)
        self.screen_on = False
        with self.assertRaises(HAError):
            await self.coordinator.async_set_picture_value("backlight", 46)
        self.assertEqual(len(self.setter_calls()), 1)
        self.assertFalse(self.coordinator.direct_available)

    async def test_standby_or_lost_transport_never_triggers_binder(self):
        for state in ("standby", "unavailable", "unknown"):
            self.hass.states[self.entity_id].state = state
            self.tv.commands.clear()
            await self.refresh()
            self.assertEqual(self.coordinator.data["status"], f"adb_{state}")
            self.assertEqual(self.tv.commands, [])
            self.assertFalse(self.coordinator.direct_available)

    async def test_power_change_in_last_source_check_blocks_setter(self):
        observe_source = self.probe.observe_source
        calls = 0

        async def turn_off_on_last_check():
            nonlocal calls
            calls += 1
            if calls == 3:
                self.hass.states[self.entity_id].state = "off"
                self.screen_on = False
            return await observe_source()

        self.probe.observe_source = turn_off_on_last_check
        with self.assertRaises(HAError):
            await self.coordinator.async_set_picture_value("backlight", 45)
        self.assertEqual(calls, 3)
        self.assertEqual(self.setter_calls(), [])

    async def test_different_signal_presets_survive_reload_and_apply(self):
        self.tv.values["backlight"] = 35
        await self.refresh()
        await self.coordinator.async_save_preset("Cinema", selected_settings=["backlight"])
        self.signal = "dolby_vision"
        self.tv.values["backlight"] = 80
        await self.refresh()
        await self.coordinator.async_save_preset("Cinema", selected_settings=["backlight"])
        self.coordinator = self.coordinator_class(self.hass, self.controller, True, lambda: self.entity_id, self.entry, self.probe)
        await self.coordinator.async_load_presets()
        self.tv.values["backlight"] = 50
        await self.refresh()
        await self.coordinator.async_apply_preset("Cinema", VideoContext("HDMI1", "dolby_vision", 0))
        self.assertEqual(self.tv.values["backlight"], 80)
        self.signal = "sdr"
        await self.refresh()
        await self.coordinator.async_apply_preset("Cinema", VideoContext("HDMI1", "sdr", 0))
        self.assertEqual(self.tv.values["backlight"], 35)

    async def test_hdmi_change_rejects_stale_slider(self):
        self.raw = "HW16"
        with self.assertRaises(HAError):
            await self.coordinator.async_set_picture_value("backlight", 27)
        self.assertEqual(self.setter_calls(), [])

    async def test_unknown_signal_allows_direct_current_but_blocks_preset(self):
        self.signal = "unknown"
        await self.refresh()
        await self.coordinator.async_set_picture_value("backlight", 33)
        self.assertEqual(self.tv.values["backlight"], 33)
        with self.assertRaises(HAError):
            await self.coordinator.async_save_preset("Cinema", selected_settings=["backlight"])

    async def test_unknown_signature_and_disabled_writes(self):
        self.coordinator.writes_enabled = False
        with self.assertRaises(HAError):
            await self.coordinator.async_set_picture_value("backlight", 33)
        self.coordinator.writes_enabled = True
        self.tv.sha = "f" * 64
        await self.refresh()
        self.assertEqual(self.coordinator.data["values"], {})
        self.assertEqual(self.coordinator.observation.input.raw_input, "HW15")
        with self.assertRaises(HAError):
            await self.coordinator.async_set_picture_value("backlight", 33)
        self.assertEqual(self.setter_calls(), [])

    async def test_ambient_guard_and_deadband(self):
        self.tv.values["backlight"] = 50
        ctx = VideoContext("HDMI1", "sdr", 0)
        await self.coordinator.async_apply_ambient(ctx, 53, 5)
        self.assertEqual(self.setter_calls(), [])
        await self.coordinator.async_apply_ambient(ctx, 70, 5)
        self.assertEqual(self.tv.values["backlight"], 70)
        self.signal = "hdr10"
        with self.assertRaises(HAError):
            await self.coordinator.async_apply_ambient(ctx, 20, 5)
        self.assertEqual(self.tv.values["backlight"], 70)

    async def test_define_and_remove_inactive_context_without_tv_write(self):
        target = VideoContext("HDMI2", "hdr10", 60)
        await self.coordinator.async_define_preset("Cinema", target, {"backlight": 80})
        self.assertEqual(self.coordinator.presets.get("Cinema", target).values["backlight"], 80)
        self.assertEqual(self.setter_calls(), [])
        await self.coordinator.async_remove_preset("Cinema", target)
        self.assertEqual(self.coordinator.presets.names(target), ())
        self.assertEqual(self.setter_calls(), [])
