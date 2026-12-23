"""Check read-only and opt-in entities without a real Home Assistant instance."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch


class HAError(Exception):
    pass


class CoordinatorEntityStub:
    available = True

    def __init__(self, coordinator):
        self.coordinator = coordinator


class ExtraEntityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        modules = {
            "homeassistant.components.binary_sensor": SimpleNamespace(BinarySensorEntity=object),
            "homeassistant.components.sensor": SimpleNamespace(
                SensorEntity=object,
                SensorDeviceClass=SimpleNamespace(ILLUMINANCE="illuminance"),
                SensorStateClass=SimpleNamespace(MEASUREMENT="measurement"),
            ),
            "homeassistant.components.switch": SimpleNamespace(SwitchEntity=object),
            "homeassistant.components.select": SimpleNamespace(SelectEntity=object),
            "homeassistant.const": SimpleNamespace(
                LIGHT_LUX="lx", EntityCategory=SimpleNamespace(DIAGNOSTIC="diagnostic")
            ),
            "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=HAError),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(CoordinatorEntity=CoordinatorEntityStub),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.module = importlib.import_module("custom_components.tcl_picture_lab.extra_entities")
        self.extras = {
            "selectable_ports": ("HDMI1", "HDMI3"),
            "arc": False, "earc": True, "system_audio": True, "cec_available": False,
            "cec_enabled": True, "wake_on_play": False, "standby_on_sleep": True,
            "volume_control": None, "hdmi1": "Conectada", "hdmi2": "Desconectada",
            "hdmi3": "Em espera ou indeterminada", "hdmi4": None, "lux": 0.0,
            "light_status": "ok", "audio_route": "ARC/eARC", "sound_mode": 5,
            "balance": 0, "night_mode": 1, "atmos": 0, "spdif_delay": 10,
            **{f"eq{i}": i for i in range(7)},
        }
        self.coordinator = SimpleNamespace(
            device_info={"name": "TCL"}, panel_active=True, writes_enabled=True,
            observation=SimpleNamespace(input=SimpleNamespace(source="HDMI1")),
            data={"extras": self.extras, "values": {"blue_light_filter": 0, "picture_mode": 0}},
            auto_light=False, extra_available=Mock(return_value=True), async_run_extra=AsyncMock(),
        )

    def entities(self, factory):
        items = factory(self.coordinator, "test")
        self.assertIsInstance(items, list)
        self.assertEqual(len(items), len({e.key for e in items}))
        return {e.key: e for e in items}

    async def setup_platform(self, name):
        platform = importlib.import_module(f"custom_components.tcl_picture_lab.{name}")
        entry = SimpleNamespace(entry_id="test", runtime_data=self.coordinator)
        entities = []
        await platform.async_setup_entry(None, entry, entities.extend)
        return entities

    async def test_platform_setup_preserves_sources_and_gates_controls(self):
        for writable in (False, True):
            self.coordinator.writes_enabled = writable
            binary = await self.setup_platform("binary_sensor")
            self.assertEqual(sum(hasattr(e, "source") for e in binary), 6)
            self.assertIn("earc", [getattr(e, "key", None) for e in binary])
            sensors = await self.setup_platform("sensor")
            self.assertIn("audio_route", [getattr(e, "key", None) for e in sensors])
            for platform, required in (("switch", "auto_light"), ("select", "audio_route")):
                entities = await self.setup_platform(platform)
                if writable:
                    self.assertIn(required, [getattr(e, "key", None) for e in entities])
                else:
                    self.assertFalse(entities)
            self.coordinator.async_run_extra.assert_not_awaited()

    async def test_diagnostic_summary_does_not_include_unfiltered_extra_data(self):
        self.coordinator.observation = None
        self.coordinator.extra_available.return_value = False
        self.coordinator.presets = SimpleNamespace(to_data=lambda: {"presets": []})
        self.coordinator.preset_names = ()
        self.coordinator.last_preset_result = None
        self.coordinator.data.update(
            screen_confirmed_on=True, firmware="V8-T653T01-LF1V632",
            extra_error="partial_readings",
        )
        self.extras["extra_payload"] = "hidden-sentinel"
        entities = await self.setup_platform("sensor")
        status = next(e for e in entities if e._attr_unique_id == "test_diagnosis")
        attrs = status.extra_state_attributes
        self.assertEqual(attrs["metodos_selecao"], {})
        self.assertEqual(attrs["transport"], "http")
        self.assertTrue(attrs["panel_active"])
        self.assertEqual(attrs["firmware"], self.coordinator.data["firmware"])
        self.assertEqual(attrs["extra_error"], "partial_readings")
        self.assertEqual(attrs["light_status"], "ok")
        self.assertNotIn("hidden-sentinel", str(attrs))
        for key in ("picture_mode", "blue_light_filter"):
            self.assertIn(key, attrs["experimental_controls"])
            self.assertNotIn(key, attrs["unsupported_controls"])
        del self.coordinator.data["extras"], self.coordinator.data["extra_error"]
        self.assertIsNone(status.extra_state_attributes["light_status"])
        self.assertIsNone(status.extra_state_attributes["extra_error"])

    def test_read_only_keeps_all_observations_and_no_controls(self):
        self.coordinator.writes_enabled = False
        self.assertFalse(self.entities(self.module.switches))
        self.assertFalse(self.entities(self.module.selects))
        binary = self.entities(self.module.binary_sensors)
        sensors = self.entities(self.module.sensors)
        self.assertCountEqual(self.extras, [*sensors, *binary, "selectable_ports"])
        self.assertIs(binary["wake_on_play"].is_on, False)
        self.assertIs(binary["standby_on_sleep"].is_on, True)
        self.assertIsNone(binary["volume_control"].is_on)
        self.assertFalse(binary["volume_control"].available)
        self.assertEqual(sensors["audio_route"].native_value, "ARC/eARC")
        self.assertFalse(sensors["hdmi4"].available)
        self.assertEqual(sensors["hdmi3"].native_value, "Em espera ou indeterminada")
        self.coordinator.panel_active = False
        self.assertFalse(any(e.available for e in [*binary.values(), *sensors.values()]))
        self.coordinator.async_run_extra.assert_not_awaited()

    async def test_hdmi_without_confirmed_ports_is_not_actionable(self):
        selector = self.entities(self.module.selects)["hdmi"]
        for ports in (None, [], ["HDMI5"]):
            self.extras["selectable_ports"] = ports
            self.assertEqual(selector.options, [])
            self.assertFalse(selector.available)
            with self.assertRaises(HAError):
                await selector.async_select_option("HDMI1")
        self.coordinator.async_run_extra.assert_not_awaited()

    def test_lux_has_units_but_raw_audio_is_opt_in_diagnostic_only(self):
        sensors = self.entities(self.module.sensors)
        lux = sensors["lux"]
        self.assertTrue(lux.available)
        self.assertEqual(lux.native_value, 0.0)
        self.assertEqual(lux._attr_native_unit_of_measurement, "lx")
        self.assertEqual(lux._attr_device_class, "illuminance")
        self.assertEqual(lux._attr_state_class, "measurement")
        self.extras.update(lux=None, light_status="stale")
        self.assertFalse(lux.available)
        self.assertEqual(sensors["light_status"].native_value, "stale")
        for key in ("sound_mode", "balance", "night_mode", "atmos", "spdif_delay", *(f"eq{i}" for i in range(7))):
            with self.subTest(key=key):
                entity = sensors[key]
                self.assertTrue(entity.available)
                self.assertEqual(entity.native_value, self.extras[key])
                self.assertIn("bruto", entity._attr_name)
                self.assertEqual(entity._attr_entity_category, "diagnostic")
                self.assertFalse(entity._attr_entity_registry_enabled_default)

    def test_writable_layout_has_distinct_ids_and_keeps_route_sensor(self):
        binary = self.entities(self.module.binary_sensors)
        self.assertNotIn("wake_on_play", binary)
        self.assertNotIn("standby_on_sleep", binary)
        sensors = self.entities(self.module.sensors)
        selects = self.entities(self.module.selects)
        self.assertIn("audio_route", sensors)
        self.assertIn("audio_route", selects)
        all_items = [*binary.values(), *sensors.values(), *selects.values(),
                     *self.entities(self.module.switches).values()]
        self.assertEqual(len(all_items), len({e._attr_unique_id for e in all_items}))
        self.assertTrue(all(e._attr_device_info is self.coordinator.device_info for e in all_items))
        self.coordinator.data = {"values": {}}
        self.assertFalse(any(e.available for e in [*binary.values(), *sensors.values()]))

    async def test_toggles_delegate_booleans_and_do_not_guess_state(self):
        switches = self.entities(self.module.switches)
        self.assertCountEqual(switches, ("auto_light", "blue_light", "wake_on_play", "standby_on_sleep"))
        for key, switch in switches.items():
            before = switch.is_on
            await switch.async_turn_on()
            self.coordinator.async_run_extra.assert_awaited_with(key, True)
            self.assertIs(switch.is_on, before)
            await switch.async_turn_off()
            self.coordinator.async_run_extra.assert_awaited_with(key, False)
        self.assertIs(switches["auto_light"].is_on, False)
        self.coordinator.auto_light = True
        self.assertIs(switches["auto_light"].is_on, True)
        for code, expected in ((0, False), (1, True), (None, None), (2, None)):
            self.coordinator.data["values"]["blue_light_filter"] = code
            self.assertIs(switches["blue_light"].is_on, expected)

    async def test_selects_confirmed_values_and_known_mode_codes_only(self):
        selects = self.entities(self.module.selects)
        self.assertCountEqual(selects, ("hdmi", "picture_mode", "audio_route"))
        self.assertEqual(selects["hdmi"].current_option, "HDMI1")
        self.assertEqual(selects["hdmi"].options, ["HDMI1", "HDMI3"])
        with self.assertRaises(HAError):
            await selects["hdmi"].async_select_option("HDMI2")
        self.assertEqual(selects["audio_route"].current_option, "ARC/eARC")
        self.assertEqual(selects["picture_mode"].current_option, "Padrão")
        self.coordinator.observation.input.source = "tv"
        self.assertIsNone(selects["hdmi"].current_option)
        self.coordinator.observation = None
        self.assertIsNone(selects["hdmi"].current_option)
        self.coordinator.data["values"]["picture_mode"] = 999
        self.assertIsNone(selects["picture_mode"].current_option)
        self.assertFalse(selects["picture_mode"].available)
        self.assertEqual(selects["picture_mode"].options, [])
        for key, bad in (("hdmi", "HDMI5"), ("picture_mode", "51"), ("audio_route", "Bluetooth")):
            with self.assertRaises(HAError):
                await selects[key].async_select_option(bad)
        self.coordinator.async_run_extra.assert_not_awaited()
        self.coordinator.data["values"]["picture_mode"] = 0
        self.assertCountEqual(selects["picture_mode"].options, self.module.mode_options(0).values())
        for key, option, expected in (
            ("audio_route", "Alto-falantes da TV", "Alto-falantes da TV"),
            ("hdmi", "HDMI3", "HDMI3"), ("picture_mode", "Jogo", 5),
        ):
            await selects[key].async_select_option(option)
            self.coordinator.async_run_extra.assert_awaited_with(key, expected)

    async def test_mode_options_follow_the_current_family_without_reloading(self):
        selector = self.entities(self.module.selects)["picture_mode"]
        self.assertIn("Jogo", selector.options)
        self.coordinator.data["values"]["picture_mode"] = 51
        self.assertNotIn("Jogo", selector.options)
        self.assertCountEqual(selector.options, ("Dolby Visão IQ", "Filme brilhante", "Filme escuro"))
        self.assertEqual(selector.current_option, "Dolby Visão IQ")
        self.assertTrue(selector.available)
        with self.assertRaises(HAError):
            await selector.async_select_option("Jogo")
        with patch.object(self.module, "mode_options", return_value={51: "Atual"}):
            self.assertFalse(selector.available)
            with self.assertRaises(HAError):
                await selector.async_select_option("Atual")
        self.coordinator.async_run_extra.assert_not_awaited()
        await selector.async_select_option("Filme escuro")
        self.coordinator.async_run_extra.assert_awaited_once_with("picture_mode", 47)

    async def test_unavailable_controls_cannot_submit_writes(self):
        self.coordinator.extra_available.return_value = False
        for control in [*self.module.selects(self.coordinator, "t"), *self.module.switches(self.coordinator, "t")]:
            self.assertFalse(control.available)
            self.coordinator.extra_available.assert_called_with(control.key)
            with self.assertRaises(HAError):
                if hasattr(control, "async_select_option"):
                    await control.async_select_option(control.options[0])
                else:
                    await control.async_turn_on()
        self.coordinator.async_run_extra.assert_not_awaited()
