"""Exercise the real coordinator and controller with a simulated HA runtime and TV."""

import importlib
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch

from custom_components.tcl_picture_lab import audio, direct_audio, direct_picture, hdmi
from custom_components.tcl_picture_lab.context import VideoContext
from custom_components.tcl_picture_lab.features import AUDIO_REFRESH, EXTRA_COMMAND
from custom_components.tcl_picture_lab.protocol import PictureController
from custom_components.tcl_picture_lab.sleep_timer import READ_TIMER
from custom_components.tcl_picture_lab.source_probe import (
    HDMI_COMMAND, INPUT_PROPERTY, POWER_COMMAND, SourceProbe, ambient_backlight,
)
from custom_components.tcl_picture_lab.transport import TransportError
from test_protocol import FakeShell


SCREEN_ON = """mWakefulness=Awake
mWakefulnessChanging=false
Logical Displays: size=1
Display 0:
mDisplayId=0
mIsEnabled=true
base=0 INTERNAL
Display Power Controllers: size=1
Display Power Controller:
mDisplayId=0
Display Power State:
mScreenState=ON
mScreenReady=true
TCL_DISPLAY_END"""


EXTRA_OUTPUT = """TCL_HDMI
  mIsCecAvailable: true
  mSystemAudioActivated: false
  mArcEstablished: true
  hdmi_cec_enabled (int): 1 (default: 1) [modifiable]
  tv_wake_on_one_touch_play (int): 0 (default: 1) [modifiable]
  tv_send_standby_on_sleep (int): 1 (default: 1) [modifiable]
TvInputHardwareInfo {id=15, type=9, hdmi_port=1}
15: com.tcl.tvinput/.TvPassThroughService/HW15
com.tcl.tvinput/.TvPassThroughService/HW15: com.tcl.tvinput/.TvPassThroughService/HW15; state: 0
TCL_AUDIO
  Devices: speaker(2)
tcl_device_out_type=2
tcl_sys_audio_balance=-2
tcl_sys_audio_sound_mode=5
TCL_LIGHT
Light Sensor GT4315_DALS_Z1: last 50 events
Light Sensor GT4315_DALS_Z1 0x00000000 | status: active | pending flush events 0
 49 (ts=101.223311, wall=15:00:01.223) 120.00, 2467.00, 0.00,
 50 (ts=102.222221, wall=15:00:02.222) 120.50, 2419.00, 0.00,
102.60 324.00
TCL_NETWORK
panelFocus=player
wlan0=192.0.2.21
service.adb.tcp.port=5555
TCL_END"""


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
        self.extra_output = EXTRA_OUTPUT
        self.commands = []
        self.hass = SimpleNamespace(states={"media_player.test_adb": SimpleNamespace(state="idle")}, storage={})
        self.entry = SimpleNamespace(entry_id="test", options={})
        self.entity_id = "media_player.test_adb"

        async def shell(command):
            self.commands.append(command)
            if command == AUDIO_REFRESH:
                return f"{self.raw}\n{self.extra_output}\n__PANEL__\n{SCREEN_ON}\n{self.raw}"
            if command == EXTRA_COMMAND:
                if isinstance(self.extra_output, TransportError):
                    raise self.extra_output
                return self.extra_output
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
                return SCREEN_ON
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

    async def test_optional_readings_are_batched_and_do_not_enable_auto_adjustment(self):
        self.assertEqual(self.commands.count(EXTRA_COMMAND), 1)
        self.assertLess(self.commands.index(READ_TIMER), self.commands.index(EXTRA_COMMAND))
        self.assertFalse(self.coordinator.auto_light)
        self.assertFalse(self.coordinator.data["extra_error"])
        extras = self.coordinator.data["extras"]
        self.assertEqual(extras["hdmi1"], "Conectada")
        self.assertTrue(extras["arc"])
        self.assertEqual(extras["audio_route"], audio.TV)
        self.assertEqual(extras["balance"], -2)
        self.assertEqual(extras["lux"], 120.5)
        self.assertEqual(extras["light_status"], "ok")
        self.assertTrue(self.coordinator.extra_available("audio_route"))
        await self.refresh()
        self.assertEqual(self.commands.count(EXTRA_COMMAND), 2)
        self.assertEqual(self.setter_calls(), [])

    async def test_media_inactive_during_operation_requires_fresh_screen_evidence(self):
        async def media_idle():
            self.hass.states[self.entity_id].state = "off"
            return self.screen_on

        with (patch.object(self.probe, "screen_on", side_effect=media_idle),
              patch.object(hdmi, "select_hdmi", new_callable=AsyncMock) as select):
            await self.coordinator.async_run_extra("hdmi", "HDMI1")
            self.assertTrue(self.coordinator.data["screen_confirmed_on"])
            self.screen_on = False
            with self.assertRaises(HAError):
                await self.coordinator.async_run_extra("hdmi", "HDMI1")
            self.assertFalse(self.coordinator.adb_active)
            select.assert_awaited_once()

    async def test_failed_optional_read_is_isolated_clears_old_values_and_recovers(self):
        original = self.coordinator.data["values"].copy()
        for output in (
            TransportError("Sem resposta ADB."),
            EXTRA_OUTPUT.removesuffix("TCL_END"),
            EXTRA_OUTPUT.replace("TCL_AUDIO", "TCL_AUDIO\nTCL_AUDIO"),
            EXTRA_OUTPUT.replace("TCL_LIGHT", "TCL_OTHER"),
        ):
            with self.subTest(output=output):
                self.extra_output = output
                await self.refresh()
                data = self.coordinator.data
                self.assertTrue(data["extra_error"])
                self.assertIsNone(data["extras"].get("audio_route"))
                self.assertIsNone(data["extras"].get("lux"))
                self.assertFalse(self.coordinator.extra_available("audio_route"))
                self.assertEqual(data["status"], "verified")
                self.assertEqual(data["values"], original)
                self.assertTrue(self.coordinator.sleep_available)
                self.assertTrue(self.coordinator.direct_available)
                self.extra_output = EXTRA_OUTPUT
                await self.refresh()
                self.assertFalse(self.coordinator.data["extra_error"])
                self.assertEqual(self.coordinator.data["extras"]["audio_route"], audio.TV)

    async def test_arc_link_alone_never_enables_audio_route_selection(self):
        self.extra_output = EXTRA_OUTPUT.replace("Devices: speaker(2)", "other")
        await self.refresh()
        self.assertTrue(self.coordinator.data["extras"]["arc"])
        self.assertIsNone(self.coordinator.data["extras"]["audio_route"])
        self.assertFalse(self.coordinator.extra_available("audio_route"))
        with patch.object(direct_audio, "select_output", new_callable=AsyncMock) as select:
            with self.assertRaises(HAError):
                await self.coordinator.async_run_extra("audio_route", audio.ARC)
            select.assert_not_awaited()

    async def test_audio_selection_checks_power_and_refreshes_confirmed_route(self):
        self.commands.clear()

        async def change_route(shell, target, guard):
            self.assertTrue(await guard())
            self.assertTrue(self.coordinator.operation_lock.locked())
            self.assertIs(shell, self.controller.shell)
            self.assertIn(POWER_COMMAND, self.commands)
            self.assertEqual(target, audio.ARC)
            self.extra_output = EXTRA_OUTPUT.replace("Devices: speaker(2)", "Devices: hdmi_earc(40001)").replace(
                "tcl_device_out_type=2", "tcl_device_out_type=16")
            return target

        with patch.object(direct_audio, "select_output", side_effect=change_route) as select:
            await self.coordinator.async_run_extra("audio_route", audio.ARC)
            select.assert_awaited_once()
        self.assertEqual(self.coordinator.data["extras"]["audio_route"], audio.ARC)
        self.assertIn(AUDIO_REFRESH, self.commands)
        self.assertNotIn(EXTRA_COMMAND, self.commands)
        self.assertNotIn(READ_TIMER, self.commands)
        self.assertEqual(self.coordinator.data["values"]["backlight"], 50)
        self.assertFalse(self.coordinator.operation_lock.locked())
        self.assertEqual(self.setter_calls(), [])

    async def test_direct_selection_preferred_and_never_falls_back_on_failure(self):
        for key, direct, attr, target in (
            ("audio_route", direct_audio, "select_output", audio.TV),
            ("picture_mode", direct_picture, "set_mode", 1),
        ):
            with (self.subTest(key=key), patch.object(direct, "supported", return_value=True),
                  patch.object(direct, attr, new_callable=AsyncMock) as send):
                self.assertEqual(self.coordinator.selection_method(key), "direct")
                await self.coordinator.async_run_extra(key, target)
                send.assert_awaited_once()
                send.side_effect = TransportError("Timeout")
                with self.assertRaises(HAError):
                    await self.coordinator.async_run_extra(key, target)
                self.assertEqual(send.await_count, 2)
                self.assertFalse(any("input keyevent" in c or "am start" in c for c in self.commands))

    async def test_audio_disagreement_requires_full_refresh_and_never_retries(self):
        self.commands.clear()
        with patch.object(direct_audio, "select_output", return_value=audio.ARC) as send:
            with self.assertRaises(HAError):
                await self.coordinator.async_run_extra("audio_route", audio.ARC)
            send.assert_awaited_once()
        self.assertIn(AUDIO_REFRESH, self.commands)
        self.assertIn(EXTRA_COMMAND, self.commands)
        self.assertEqual(self.coordinator.data["extras"]["audio_route"], audio.TV)

    async def test_menu_or_ambiguous_focus_blocks_only_picture_mode(self):
        with patch.object(direct_picture, "supported", return_value=True):
            for text in ("panelFocus=other", "", "panelFocus=other\npanelFocus=player"):
                self.extra_output = EXTRA_OUTPUT.replace("panelFocus=player", text)
                await self.refresh()
                self.assertFalse(self.coordinator.extra_available("picture_mode"))
                self.assertTrue(self.coordinator.extra_available("audio_route"))

    async def test_audio_snapshot_rejects_partial_or_changed_context(self):
        from custom_components.tcl_picture_lab.features import confirmed_audio_extras

        self.assertLess(len(AUDIO_REFRESH.encode()), 4096)
        frame = await self.controller.shell(AUDIO_REFRESH)
        for response in (frame[:-1], frame.replace("HW15", "HW16"), frame.replace("=ON", "=OFF"),
                         frame.replace("TCL_END", ""), frame + "\n__PANEL__\n"):
            with self.subTest(sample=response[-18:]), self.assertRaises(ValueError):
                confirmed_audio_extras(response, self.probe.input_map, self.coordinator.observation)

    async def test_no_automatic_menu_by_default_or_after_unverified_change(self):
        self.entry.options.clear()
        self.coordinator = self.coordinator_class(
            self.hass, self.controller, True, lambda: self.entity_id, self.entry, self.probe,
        )
        self.tv.firmware = "other"
        await self.refresh()
        for key, target in (("audio_route", audio.ARC), ("picture_mode", 1)):
            with self.subTest(key=key):
                self.assertFalse(self.coordinator.extra_available(key))
                with self.assertRaises(HAError):
                    await self.coordinator.async_run_extra(key, target)
        self.assertFalse(self.coordinator.extra_available("sound_menu"))
        self.assertTrue(self.coordinator.direct_available)
        self.tv.firmware = "V8-T653T01-LF1V632"
        await self.refresh()
        self.tv.firmware = "changed"
        with self.assertRaisesRegex(HAError, "firmware"):
            await self.coordinator.async_run_extra("audio_route", audio.ARC)
        self.assertFalse(any("am start" in command for command in self.commands))

    async def test_audio_selection_denied_on_stale_permissions_binding_power_or_firmware(self):
        for cause in ("disabled", "unlinked", "unavailable", "asleep", "firmware"):
            with self.subTest(cause=cause), patch.object(direct_audio, "select_output", new_callable=AsyncMock) as select:
                self.commands.clear()
                if cause == "disabled":
                    self.coordinator.writes_enabled = False
                elif cause == "unlinked":
                    self.entity_id = None
                elif cause == "unavailable":
                    self.hass.states[self.entity_id].state = "unavailable"
                elif cause == "asleep":
                    self.screen_on = False  # media_player still reports idle
                else:
                    self.tv.sha = "f" * 64
                with self.assertRaises(HAError):
                    await self.coordinator.async_run_extra("audio_route", audio.ARC)
                select.assert_not_awaited()
                if cause == "asleep":
                    self.assertIn(POWER_COMMAND, self.commands)
                self.coordinator.writes_enabled = True
                self.entity_id = "media_player.test_adb"
                self.hass.states[self.entity_id].state = "idle"
                self.screen_on = True
                self.tv.sha = self.controller.profile.jar_sha256
                await self.refresh()
        self.assertEqual(self.setter_calls(), [])

    async def test_removed_navigation_never_reaches_adb(self):
        self.commands.clear()
        for name in ("sound_menu", "picture_menu", "caption_menu", "equalizer_menu",
                     "advanced_sound_menu", "cec_menu", "audio_only", "unknown_menu"):
            with self.subTest(name=name), self.assertRaises(HAError):
                await self.coordinator.async_run_extra(name)
        self.assertEqual(self.commands, [])

    async def test_hdmi_and_cec_dispatch_require_readable_ports_and_enabled_cec(self):
        with (
            patch.object(hdmi, "select_hdmi", new_callable=AsyncMock) as select,
            patch.object(hdmi, "set_cec", new_callable=AsyncMock) as toggle,
        ):
            await self.coordinator.async_run_extra("hdmi", "HDMI1")
            select.assert_awaited_once_with(self.controller.shell, self.probe, "HDMI1")
            await self.coordinator.async_run_extra("wake_on_play", True)
            toggle.assert_awaited_once_with(self.controller.shell, "wake_on_play", True)
            self.extra_output = (
                EXTRA_OUTPUT.replace("hdmi_port=1", "hdmi_port=0")
                .replace("hdmi_cec_enabled (int): 1", "hdmi_cec_enabled (int): 0")
            )
            await self.refresh()
            for key, value in (("hdmi", "HDMI1"), ("standby_on_sleep", False), ("wake_on_play", True)):
                with self.assertRaises(HAError):
                    await self.coordinator.async_run_extra(key, value)
            select.assert_awaited_once()
            toggle.assert_awaited_once()

    async def test_temporary_backlight_does_not_request_persistence_or_accept_invalid_levels(self):
        for level in (True, 36.5, -1, 101):
            with self.assertRaises(HAError):
                await self.coordinator.async_run_extra("temporary_backlight", level)
        self.assertFalse(self.setter_calls())
        await self.coordinator.async_run_extra("temporary_backlight", 36)
        self.assertEqual(self.setter_calls(), ["service call tcl_tv_display 100 i32 0 i32 36 i32 0"])
        self.assertEqual(self.coordinator.data["values"]["backlight"], 36)

    async def test_auto_light_requires_fresh_unsaturated_sdr_and_can_be_disarmed_offline(self):
        for signal, sample in (
            ("unknown", EXTRA_OUTPUT), ("hdr10", EXTRA_OUTPUT),
            ("sdr", EXTRA_OUTPUT.replace("120.50", "255.00")),
            ("sdr", EXTRA_OUTPUT.replace("102.60", "110.00")),
        ):
            self.signal = signal
            self.extra_output = sample
            await self.refresh()
            self.assertFalse(self.coordinator.extra_available("auto_light"))
            with self.assertRaises(HAError):
                await self.coordinator.async_run_extra("auto_light", True)
        self.signal = "sdr"
        self.extra_output = EXTRA_OUTPUT
        await self.refresh()
        await self.coordinator.async_run_extra("auto_light", True)
        await self.refresh()
        self.assertFalse(self.setter_calls())
        await self.refresh()
        target = ambient_backlight(120.5)
        self.assertEqual(self.setter_calls(), [f"service call tcl_tv_display 100 i32 0 i32 {target} i32 0"])
        self.assertEqual(self.coordinator.data["values"]["backlight"], target)
        self.entity_id = None
        await self.refresh()
        self.commands.clear()
        self.assertTrue(self.coordinator.extra_available("auto_light"))
        await self.coordinator.async_run_extra("auto_light", False)
        self.assertFalse(self.coordinator.auto_light)
        self.assertEqual(self.commands, [])

    async def test_auto_light_turns_off_if_screen_sleeps_before_adjustment(self):
        await self.coordinator.async_run_extra("auto_light", True)
        await self.refresh()
        self.screen_on = False  # The ADB media player has not caught up yet.
        await self.refresh()
        self.assertFalse(self.coordinator.auto_light)
        self.assertEqual(self.coordinator.data["extra_error"], "auto_light_stopped")
        self.assertEqual(self.setter_calls(), [])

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
