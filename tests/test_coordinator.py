"""Exercise the real coordinator and controller with a simulated HA runtime and TV."""

import importlib
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from custom_components.tcl_picture_lab.context import VideoContext
from custom_components.tcl_picture_lab.protocol import PictureController
from custom_components.tcl_picture_lab.source_probe import INPUT_PROPERTY, SourceProbe
from test_protocol import FakeShell


class HAError(Exception):
    pass


class CoordinatorStub:
    def __init__(self, hass, *args, **kwargs):
        self.hass = hass
        self.data = None

    def async_set_updated_data(self, data):
        self.data = data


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
        self.hass = SimpleNamespace(states={"media_player.test_adb": SimpleNamespace(state="idle")}, storage={})
        self.entry = SimpleNamespace(entry_id="test")

        async def shell(command):
            if command == INPUT_PROPERTY:
                return self.raw
            return await self.tv(command)

        async def signal_provider(source, raw):
            return self.signal

        self.controller = PictureController(shell)
        self.probe = SourceProbe(shell, {"HW15": "HDMI1", "HW16": "HDMI2"}, signal_provider)
        self.coordinator_class = load_coordinator()
        self.coordinator = self.coordinator_class(self.hass, self.controller, True, "media_player.test_adb", self.entry, self.probe)
        await self.refresh()

    async def refresh(self):
        self.coordinator.async_set_updated_data(await self.coordinator._async_update_data())

    def setter_calls(self):
        return [command for command in self.tv.commands if command.startswith("service call tcl_tv_display 100 ")]

    async def test_different_signal_presets_survive_reload_and_apply(self):
        self.tv.values["backlight"] = 35
        await self.refresh()
        await self.coordinator.async_save_preset("Cinema", selected_settings=["backlight"])
        self.signal = "dolby_vision"
        self.tv.values["backlight"] = 80
        await self.refresh()
        await self.coordinator.async_save_preset("Cinema", selected_settings=["backlight"])
        self.coordinator = self.coordinator_class(self.hass, self.controller, True, "media_player.test_adb", self.entry, self.probe)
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
