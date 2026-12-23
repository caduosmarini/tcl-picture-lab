"""Exercise entry setup, ADB state events and sensor readings without a real TV."""

import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components.tcl_picture_lab import async_setup_entry
from custom_components.tcl_picture_lab.const import (
    CONF_ADB_ENTITY,
    CONF_ADB_ENTRY_ID,
    CONF_ADB_UNIQUE_ID,
    CONF_ENABLE_WRITES,
)
from custom_components.tcl_picture_lab.features import EXTRA_COMMAND
from custom_components.tcl_picture_lab.protocol import SETTINGS
from custom_components.tcl_picture_lab.source_probe import HDMI_COMMAND, INPUT_PROPERTY, POWER_COMMAND
from test_coordinator import EXTRA_OUTPUT, SCREEN_ON, CoordinatorStub, HAError, StoreStub
from test_protocol import FakeShell


SCREEN_OFF = SCREEN_ON.replace("=Awake", "=Asleep").replace("=ON", "=OFF")


class ImmediateCoordinator(CoordinatorStub):
    """Run coordinator requests immediately, without HA's timer and debounce."""

    async def async_request_refresh(self):
        self.async_set_updated_data(await self._async_update_data())

    async_config_entry_first_refresh = async_request_refresh


class CoordinatorEntityStub:
    available = True

    def __init__(self, coordinator):
        self.coordinator = coordinator


class ADBRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tv = FakeShell()
        self.responses = {POWER_COMMAND: SCREEN_OFF, HDMI_COMMAND: "HW15\nHW15", EXTRA_COMMAND: EXTRA_OUTPUT}
        self.current = "media_player.renamed_tv"
        self.entry = SimpleNamespace(
            entry_id="picture_lab",
            data={
                CONF_ADB_ENTITY: "media_player.previous_tv",
                CONF_ADB_ENTRY_ID: "adb_entry",
                CONF_ADB_UNIQUE_ID: "original_tv",
                CONF_ENABLE_WRITES: False,
            },
            options={},
            async_on_unload=self.addCleanup,
        )
        tv_entity = SimpleNamespace(
            entity_id=self.current, platform="androidtv", config_entry_id="adb_entry",
            unique_id="original_tv", disabled_by=None,
        )
        lookup = {("media_player", "androidtv", "original_tv"): self.current}
        registry = SimpleNamespace(
            async_get_entity_id=lambda *key: lookup.get(key),
            async_get={self.current: tv_entity}.get,
        )
        helpers = ModuleType("homeassistant.helpers")
        helpers.entity_registry = SimpleNamespace(
            async_get=lambda hass: registry,
            EVENT_ENTITY_REGISTRY_UPDATED="entity_registry_updated",
        )
        self.track_state = Mock(return_value=Mock())
        modules = {
            "homeassistant": ModuleType("homeassistant"),
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.device_registry": SimpleNamespace(DeviceInfo=dict),
            "homeassistant.helpers.event": SimpleNamespace(async_track_state_change_event=self.track_state),
            "homeassistant.helpers.storage": SimpleNamespace(Store=StoreStub),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(
                DataUpdateCoordinator=ImmediateCoordinator, CoordinatorEntity=CoordinatorEntityStub,
            ),
            "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=HAError),
            "homeassistant.components.sensor": SimpleNamespace(
                SensorEntity=object,
                SensorStateClass=SimpleNamespace(MEASUREMENT="measurement"),
                SensorDeviceClass=SimpleNamespace(ILLUMINANCE="illuminance"),
            ),
            "homeassistant.const": SimpleNamespace(LIGHT_LUX="lx", EntityCategory=SimpleNamespace(DIAGNOSTIC="diagnostic")),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.call = AsyncMock(side_effect=self.adb_service)
        self.addCleanup(self.check_read_only_calls)
        self.hass = SimpleNamespace(
            states={self.current: SimpleNamespace(state="off")},
            storage={},
            bus=SimpleNamespace(async_listen=Mock(return_value=Mock())),
            services=SimpleNamespace(async_call=self.call),
            config_entries=SimpleNamespace(
                async_forward_entry_setups=self.setup_sensors,
                async_get_entry={"adb_entry": SimpleNamespace(
                    domain="androidtv", data={"host": "192.0.2.21", "port": 5555, "adb_server_port": 5037},
                )}.get,
            ),
        )
        self.assertTrue(await async_setup_entry(self.hass, self.entry))
        self.assertEqual(self.status.native_value, "adb_off")
        self.assertIs(self.status.extra_state_attributes["screen_confirmed_on"], False)
        self.assertFalse(self.status.extra_state_attributes["writes_enabled"])
        self.assertEqual([call.args[2]["command"] for call in self.call.await_args_list], [POWER_COMMAND])

    async def setup_sensors(self, entry, platforms):
        from custom_components.tcl_picture_lab.sensor import (
            ConnectionSensor, ContextSensor, PictureSensor, PictureStatus, async_setup_entry as setup,
        )

        self.assertIn("sensor", platforms)
        sensors = []
        await setup(self.hass, entry, sensors.extend)
        self.status = next(sensor for sensor in sensors if isinstance(sensor, PictureStatus))
        self.connection = {s.key: s for s in sensors if isinstance(s, ConnectionSensor)}
        self.source = next(sensor for sensor in sensors if isinstance(sensor, ContextSensor) and sensor.key == "source")
        self.readings = {sensor.key: sensor for sensor in sensors if isinstance(sensor, PictureSensor)}
        self.extras = {
            sensor.key: sensor for sensor in sensors
            if getattr(sensor, "key", None) in ("audio_route", "hdmi1", "lux", "sound_mode")
        }

    async def adb_service(self, domain, service, data, *, target, blocking, return_response):
        command = data["command"]
        response = self.responses[command] if command in self.responses else await self.tv(command)
        return {self.current: {"adb_response": response}}

    def check_read_only_calls(self):
        # Check outside the service so transport exception handling cannot hide failures.
        getters = {setting.getter for setting in SETTINGS.values()}
        for call in self.call.await_args_list:
            domain, service, data = call.args
            self.assertEqual((domain, service), ("androidtv", "adb_command"))
            self.assertEqual(call.kwargs["target"], {"entity_id": self.current})
            self.assertTrue(call.kwargs["blocking"] and call.kwargs["return_response"])
            command = data["command"]
            if command == EXTRA_COMMAND:
                self.assertEqual(command.count("service call adb 10 |"), 1)
                self.assertNotRegex(command.replace("service call adb 10 |", ""),
                                    r"\b(input (tap|keyevent)|am start|put|delete|service call)\b")
                continue
            if command in (POWER_COMMAND, HDMI_COMMAND, INPUT_PROPERTY):
                continue
            for part in command.split("; "):
                if part.startswith("service call"):
                    self.assertIn(int(part.split()[3]), getters)
                elif part.startswith("echo "):
                    self.assertRegex(part, r"^echo __TCL_[0-9]+__$")
                else:
                    self.assertTrue(part.startswith(("getprop ", "sha256sum ")))

    async def change_state(self, value):
        hass, entity_id, callback = self.track_state.call_args.args
        self.assertIs(hass, self.hass)
        self.assertEqual(entity_id, self.current)
        previous = hass.states[entity_id]
        current = hass.states[entity_id] = SimpleNamespace(state=value)
        await callback(SimpleNamespace(data={"entity_id": entity_id, "old_state": previous, "new_state": current}))

    async def test_offline_announcement_never_activates_controls_or_survives_a_host_change(self):
        with patch("custom_components.tcl_picture_lab.connection.async_discover_wifi_port",
                   new_callable=AsyncMock, return_value=42315) as discover:
            await self.change_state("unavailable")
            discover.assert_awaited_once_with(self.hass, "192.0.2.21")
            sensor = self.connection["debug_port"]
            self.assertEqual(sensor.native_value, 42315)
            self.assertIn("mDNS", sensor.extra_state_attributes["origem"])
            self.assertFalse(self.entry.runtime_data.adb_active)
            self.assertEqual(self.status.native_value, "adb_unavailable")
            self.assertFalse(self.status.extra_state_attributes["confirmed_readings"])
            self.assertNotIn("192.0.2.21", str(self.status.extra_state_attributes))
            self.hass.config_entries.async_get_entry("adb_entry").data["host"] = "192.0.2.22"
            self.assertFalse(sensor.available)
            discover.return_value = None
            await self.entry.runtime_data.async_request_refresh()
            self.assertFalse(sensor.available)

    async def test_virtual_display_does_not_block_our_panel_and_reports_network(self):
        self.assertEqual(self.connection["tv_ip"].native_value, "192.0.2.21")
        self.assertFalse(self.connection["debug_port"].available)
        self.assertIsNone(self.connection["debug_port"].native_value)
        self.responses[POWER_COMMAND] = SCREEN_ON.replace("size=1", "size=2").replace(
            "Display Power Controllers:",
            "Display 7:\nmDisplayId=7\nmIsEnabled=true\nbase=7 VIRTUAL\nDisplay Power Controllers:",
        ).replace("TCL_DISPLAY_END", "Display Power Controller:\nmDisplayId=7\nDisplay Power State:\n"
                  "mScreenState=ON\nmScreenReady=true\nTCL_DISPLAY_END")
        self.responses[EXTRA_COMMAND] = EXTRA_OUTPUT.replace("TCL_END", "service.adb.tls.port=37631\nTCL_END")
        await self.entry.runtime_data.async_request_refresh()
        self.assertTrue(self.status.extra_state_attributes["screen_confirmed_on"])
        self.assertCountEqual(self.status.extra_state_attributes["confirmed_readings"], SETTINGS)
        self.assertEqual(self.connection["tv_ip"].extra_state_attributes["origem"], "TV")
        self.assertEqual(self.connection["debug_port"].native_value, 37631)
        self.assertIn("TLS", self.connection["debug_port"].extra_state_attributes["origem"])
        self.assertNotIn("192.0.2.21", str(self.status.extra_state_attributes))
        self.responses[POWER_COMMAND] = self.responses[POWER_COMMAND].replace("=ON", "=OFF", 1)
        await self.entry.runtime_data.async_request_refresh()
        self.assertEqual(self.status.native_value, "adb_off")
        self.assertFalse(self.readings["backlight"].available)
        self.assertFalse(self.connection["debug_port"].available)
        self.assertIsNone(self.connection["debug_port"].native_value)
        self.tv.commands.clear()
        await self.change_state("playing")
        self.assertEqual(self.status.native_value, "panel_not_confirmed")
        self.assertFalse(self.readings["backlight"].available)
        self.assertEqual(self.tv.commands, [])

    async def test_playing_restores_readings_with_stale_id_and_empty_input_map(self):
        self.responses[POWER_COMMAND] = SCREEN_ON
        await self.change_state("playing")
        self.assertEqual(self.status.native_value, "context_incomplete")
        attributes = self.status.extra_state_attributes
        self.assertEqual(attributes["adb_entity_id"], self.current)
        self.assertEqual(attributes["adb_entity_state"], "playing")
        self.assertEqual(attributes["display_jar_sha256"], self.tv.sha)
        self.assertEqual(attributes["raw_input"], "HW15")
        self.assertFalse(attributes["context_verified"])
        self.assertCountEqual(attributes["confirmed_readings"], SETTINGS)
        self.assertTrue(self.readings["backlight"].available)
        self.assertEqual(self.readings["backlight"].native_value, self.tv.values["backlight"])

        self.responses[POWER_COMMAND] = SCREEN_OFF
        await self.change_state("off")
        self.assertFalse(self.readings["backlight"].available)
        self.assertEqual(self.status.extra_state_attributes["confirmed_readings"], [])

    async def test_media_session_flapping_only_checks_power_until_real_sleep(self):
        self.responses[POWER_COMMAND] = SCREEN_ON
        await self.change_state("playing")
        coordinator = self.entry.runtime_data
        coordinator.async_update_listeners = Mock()
        previous_calls = self.call.await_count
        # async_set_updated_data would defer the scheduled poll on every oscillation.
        with patch.object(coordinator, "async_set_updated_data") as publish:
            for _ in range(3):
                await self.change_state("off")
                self.assertTrue(coordinator.adb_active)
                self.assertIs(self.status.extra_state_attributes["screen_confirmed_on"], True)
                await self.change_state("playing")
            publish.assert_not_called()
        coordinator.async_update_listeners.assert_called_once()
        commands = [call.args[2]["command"] for call in self.call.await_args_list[previous_calls:]]
        self.assertEqual(commands, [POWER_COMMAND] * 3)
        self.assertTrue(self.readings["backlight"].available)

        self.responses[POWER_COMMAND] = SCREEN_OFF
        await self.change_state("off")
        self.assertEqual(self.status.native_value, "adb_off")
        self.assertFalse(self.readings["backlight"].available)
        self.responses[POWER_COMMAND] = SCREEN_ON
        await self.change_state("playing")
        self.assertTrue(self.readings["backlight"].available)

    async def test_read_only_extras_share_one_call_and_recover_after_empty_adb_response(self):
        self.responses[POWER_COMMAND] = SCREEN_ON
        await self.change_state("playing")
        coordinator = self.entry.runtime_data
        commands = [call.args[2]["command"] for call in self.call.await_args_list]
        self.assertEqual(commands.count(EXTRA_COMMAND), 1)
        self.assertFalse(coordinator.extra_available("audio_route"))
        self.assertFalse(coordinator.auto_light)
        expected = {"hdmi1": "Conectada", "audio_route": "Alto-falantes da TV", "lux": 120.5, "sound_mode": 5}
        self.assertEqual({key: sensor.native_value for key, sensor in self.extras.items()}, expected)
        self.assertTrue(all(sensor.available for sensor in self.extras.values()))
        self.assertEqual(self.status.extra_state_attributes["light_status"], "ok")

        self.responses[EXTRA_COMMAND] = ""
        await coordinator.async_request_refresh()
        self.assertTrue(self.status.extra_state_attributes["extra_error"])
        self.assertFalse(any(sensor.available for sensor in self.extras.values()))
        self.assertTrue(self.readings["backlight"].available)
        self.assertCountEqual(self.status.extra_state_attributes["confirmed_readings"], SETTINGS)

        self.responses[EXTRA_COMMAND] = EXTRA_OUTPUT
        await coordinator.async_request_refresh()
        self.assertFalse(self.status.extra_state_attributes["extra_error"])
        self.assertTrue(all(sensor.available for sensor in self.extras.values()))
        self.responses[POWER_COMMAND] = SCREEN_OFF
        await self.change_state("off")
        self.assertFalse(any(sensor.available for sensor in self.extras.values()))

    async def test_off_player_on_awake_hdmi_tv_recovers_on_periodic_refresh(self):
        raw = "com.tcl.tvinput/.TvPassThroughService/HDMI300004"
        self.responses[POWER_COMMAND] = SCREEN_ON
        self.responses[HDMI_COMMAND] = (
            f"{raw}\n"
            f"4: {raw}\n"
            "port_id: 3, type: HDMI_IN, address: 0x3000, cec: true\n"
            "mActiveSource: (0x04, 0x3000)\n"
            f"{raw}"
        )
        await self.entry.runtime_data.async_request_refresh()
        attributes = self.status.extra_state_attributes
        self.assertEqual(attributes["adb_entity_state"], "off")
        self.assertIs(attributes["screen_confirmed_on"], True)
        self.assertEqual(attributes["raw_input"], raw)
        self.assertEqual(self.source.native_value, "HDMI3")
        self.assertEqual(attributes["display_jar_sha256"], self.tv.sha)
        self.assertCountEqual(attributes["confirmed_readings"], SETTINGS)
        self.assertTrue(self.readings["backlight"].available)
        self.assertEqual(self.readings["backlight"].native_value, self.tv.values["backlight"])
        self.assertFalse(attributes["context_verified"])
        self.assertFalse(self.entry.runtime_data.direct_available)

        self.responses[POWER_COMMAND] = SCREEN_OFF
        previous_calls = self.call.await_count
        await self.entry.runtime_data.async_request_refresh()
        self.assertEqual(self.call.await_count, previous_calls + 1)
        self.assertEqual(self.call.await_args.args[2]["command"], POWER_COMMAND)
        self.assertFalse(self.readings["backlight"].available)
        self.assertIs(self.status.extra_state_attributes["screen_confirmed_on"], False)

    async def test_unknown_firmware_prevents_binder_access_on_wake(self):
        self.tv.sha = "f" * 64
        self.responses[POWER_COMMAND] = SCREEN_ON
        await self.change_state("playing")
        attributes = self.status.extra_state_attributes
        self.assertEqual(attributes["display_jar_sha256"], self.tv.sha)
        self.assertEqual(attributes["confirmed_readings"], [])
        self.assertFalse(self.readings["backlight"].available)
        self.assertFalse(any(cmd.startswith("service call") for cmd in self.tv.commands))
        self.assertNotIn(EXTRA_COMMAND, [call.args[2]["command"] for call in self.call.await_args_list])
        self.assertFalse(any(sensor.available for sensor in self.extras.values()))
