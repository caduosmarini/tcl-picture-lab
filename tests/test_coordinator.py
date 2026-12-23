"""Exercise HTTP coordination, permissions and presets without an HA installation."""

import asyncio
from datetime import datetime, timedelta, timezone
import importlib
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from custom_components.tcl_picture_lab.bridge import AuthError, BridgeError
from custom_components.tcl_picture_lab.context import VideoContext


class HAError(Exception):
    """Stand-in also used by the number entity tests."""


class AuthFailed(HAError):
    pass


class UpdateFailed(Exception):
    pass


class CoordinatorStub:
    def __init__(self, hass, *args, **kwargs):
        self.hass = hass
        self.data = None
        self.last_update_success = False

    def async_set_updated_data(self, data):
        self.data = data
        self.last_update_success = True

    def async_set_update_error(self, error):
        self.last_update_success = False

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
        "homeassistant.exceptions": SimpleNamespace(
            HomeAssistantError=HAError, ConfigEntryAuthFailed=AuthFailed,
        ),
        "homeassistant.helpers": ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.device_registry": SimpleNamespace(DeviceInfo=dict),
        "homeassistant.helpers.storage": SimpleNamespace(Store=StoreStub),
        "homeassistant.helpers.update_coordinator": SimpleNamespace(
            DataUpdateCoordinator=CoordinatorStub, UpdateFailed=UpdateFailed,
        ),
    }
    with patch.dict(sys.modules, stubs):
        return importlib.import_module("custom_components.tcl_picture_lab.coordinator").PictureCoordinator


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.frame = {
            "api": 2, "online": True, "firmware": "V8-T653T01-LF1V632",
            "can_picture": True, "can_mode": True, "can_audio": True,
            "screen_on": True, "mode": 51, "input": "HDMI3", "raw_input": "HW17",
            "backlight": 75, "contrast": 90, "color_space": 1,
            "audio": "arc", "blue_light": False, "blue_light_filter": 0,
            "sleep_timeout": 1800, "sleep_minimum": 600, "sleep_maximum": 43200,
            "cec_enabled": True, "standby_on_sleep": False, "wake_on_play": True,
            "selectable_ports": ["HDMI1", "HDMI3"], "wifi_port": 42000,
            "light_status": "ok", "lux": 4.0,
        }
        now = datetime.now(timezone.utc)
        self.sensor = SimpleNamespace(
            state="SDR", attributes={"source": "HDMI3"}, last_reported=now, last_updated=now,
        )
        self.hass = SimpleNamespace(states={"sensor.format": self.sensor}, storage={})
        self.entry = SimpleNamespace(
            entry_id="test", data={"allow_writes": True, "signal_sensor": "sensor.format"}
        )
        self.client = SimpleNamespace(
            state=AsyncMock(side_effect=self.frame.copy),
            adjust=AsyncMock(side_effect=self.adjust),
        )
        self.factory = load_coordinator()
        self.co = self.factory(self.hass, self.client, self.entry)
        await self.refresh()

    async def adjust(self, key, value, **expected):
        """Mimic the app's optimistic concurrency check and confirmed result."""
        for name, old in expected.items():
            actual = self.frame["backlight" if name == "previous" else name]
            if actual != old:
                raise BridgeError("Context changed on the TV")
        self.frame[{"temporary_backlight": "backlight", "hdmi": "input"}.get(key, key)] = value
        if key == "hdmi":
            self.frame["raw_input"] = "HW15"
        return self.frame.copy()

    async def refresh(self):
        self.co.async_set_updated_data(await self.co._async_update_data())

    async def test_full_read_uses_one_request_and_preserves_metadata(self):
        self.client.state.assert_awaited_once_with()
        self.client.adjust.assert_not_awaited()
        self.assertTrue(self.co.direct_available)
        self.assertTrue(self.co.sleep_available)
        self.assertEqual(self.co.observation.video_context, VideoContext("HDMI3", "sdr", 51))
        self.assertEqual(self.co.data["extras"]["audio_route"], "ARC/eARC")
        self.assertEqual(self.co.data["wifi_port"], 42000)
        self.assertEqual(self.co.data["values"]["contrast"], 90)
        self.assertFalse(self.co.auto_light)

    async def test_authentication_and_connection_failures_are_distinct(self):
        for error, expected in ((AuthError(), AuthFailed), (BridgeError(), UpdateFailed)):
            with self.subTest(error=type(error)), self.assertRaises(expected):
                self.client.state.side_effect = error
                await self.refresh()
        self.client.adjust.assert_not_awaited()

    async def test_no_writes_if_disabled_stale_or_asleep(self):
        for reason in ("disabled", "stale", "asleep"):
            with self.subTest(reason=reason):
                self.co.writes_enabled = reason != "disabled"
                self.frame["screen_on"] = reason != "asleep"
                await self.refresh()
                self.co.last_update_success = reason != "stale"
                with self.assertRaises(HAError):
                    await self.co.async_set_picture_value("backlight", 55)
                with self.assertRaises(HAError):
                    await self.co.async_run_extra("audio_route", "Alto-falantes da TV")
                with self.assertRaises(HAError):
                    await self.co.async_set_sleep_timeout(1200)
        self.client.adjust.assert_not_awaited()

    async def test_picture_change_carries_cached_context_and_previous_level(self):
        await self.co.async_set_picture_value("backlight", 67)
        self.client.adjust.assert_awaited_once_with(
            "backlight", 67, input="HDMI3", raw_input="HW17", mode=51, previous=75
        )
        self.assertEqual(self.co.data["values"]["backlight"], 67)
        self.client.state.assert_awaited_once()

    async def test_partial_confirmation_keeps_other_fields_when_context_matches(self):
        self.client.adjust.side_effect = None
        self.client.adjust.return_value = {
            "screen_on": True, "input": "HDMI3", "raw_input": "HW17", "mode": 51, "backlight": 32
        }
        await self.co.async_set_picture_value("backlight", 32)
        self.assertEqual(self.co.data["values"]["backlight"], 32)
        self.assertEqual(self.co.data["values"]["contrast"], 90)
        self.assertEqual(self.co.data["sleep_timer"].seconds, 1800)
        self.client.state.assert_awaited_once()

    async def test_mode_change_refreshes_values_after_compact_reply(self):
        async def mode(key, value, **expected):
            self.frame.update(mode=value, backlight=21)
            return {"input": "HDMI3", "raw_input": "HW17", "mode": value}

        self.client.adjust.side_effect = mode
        await self.co.async_run_extra("picture_mode", 46)
        self.client.adjust.assert_awaited_once_with("mode", 46, input="HDMI3", raw_input="HW17", mode=51)
        self.assertEqual(self.client.state.await_count, 2)
        self.assertEqual(self.co.data["values"]["backlight"], 21)
        self.assertEqual(self.co.observation.picture_mode, 46)

    async def test_changed_context_or_value_is_not_replayed(self):
        for key, value in (("input", "HDMI1"), ("mode", 47), ("raw_input", "HW15"), ("backlight", 60)):
            with self.subTest(key=key):
                await self.refresh()
                self.client.adjust.reset_mock()
                old = self.frame[key]
                self.frame[key] = value
                with self.assertRaises(HAError):
                    await self.co.async_set_picture_value("backlight", 44)
                self.client.adjust.assert_awaited_once()
                self.assertFalse(self.co.direct_available)
                self.frame[key] = old

    async def test_signal_change_rejected_before_network_write(self):
        self.sensor.state = "HDR10"
        with self.assertRaises(HAError):
            await self.co.async_set_picture_value("contrast", 45)
        self.client.adjust.assert_not_awaited()

    async def test_read_only_missing_or_invalid_setting_is_not_sent(self):
        self.frame.update(contrast=True, dynamic_contrast=9, black_level=45)
        await self.refresh()
        self.assertNotIn("contrast", self.co.data["values"])
        self.assertNotIn("dynamic_contrast", self.co.data["values"])
        for key, value in (("contrast", 70), ("black_level", 55), ("backlight", True),
                           ("backlight", 101), ("color_space", -1), ("picture_mode", 47)):
            with self.subTest(key=key, value=value), self.assertRaises(HAError):
                await self.co.async_set_picture_value(key, value)
        self.client.adjust.assert_not_awaited()

    async def test_unknown_input_blocks_picture_but_not_confirmed_audio(self):
        self.frame.update(input=None, raw_input=None, can_picture=False, can_mode=False)
        await self.refresh()
        self.assertFalse(self.co.direct_available)
        self.assertFalse(self.co.extra_available("picture_mode"))
        self.assertTrue(self.co.extra_available("audio_route"))
        await self.co.async_run_extra("audio_route", "Alto-falantes da TV")
        self.client.adjust.assert_awaited_once_with("audio", "tv")
        self.assertEqual(self.co.data["extras"]["audio_route"], "Alto-falantes da TV")

    async def test_link_presence_does_not_substitute_for_audio_route_evidence(self):
        for audio, allowed in (("arc", False), (None, True)):
            self.frame.update(audio=audio, can_audio=allowed, arc=True)
            await self.refresh()
            with self.assertRaises(HAError):
                await self.co.async_run_extra("audio_route", "ARC/eARC")
        self.client.adjust.assert_not_awaited()

    async def test_hdmi_and_cec_require_independent_evidence(self):
        self.frame.update(cec_enabled=False, selectable_ports=[])
        await self.refresh()
        for key, value in (("wake_on_play", False), ("hdmi", "HDMI1"), ("open_menu", True)):
            with self.assertRaises(HAError):
                await self.co.async_run_extra(key, value)
        self.client.adjust.assert_not_awaited()
        self.frame.update(cec_enabled=True, selectable_ports=["HDMI1", "HDMI3"])
        await self.refresh()
        await self.co.async_run_extra("wake_on_play", False)
        self.client.adjust.assert_awaited_with("wake_on_play", False)
        await self.co.async_run_extra("hdmi", "HDMI1")
        self.client.adjust.assert_awaited_with("hdmi", "HDMI1")
        self.assertEqual(self.co.observation.input.source, "HDMI1")

    async def test_sleep_uses_reported_bounds_and_integer_seconds(self):
        for invalid in (599, 43201, 1800.0, True):
            with self.subTest(value=invalid), self.assertRaises(HAError):
                await self.co.async_set_sleep_timeout(invalid)
        self.client.adjust.assert_not_awaited()
        await self.co.async_set_sleep_timeout(1200)
        self.client.adjust.assert_awaited_once_with("sleep_timeout", 1200)
        self.assertEqual(self.co.data["sleep_timer"].seconds, 1200)

    async def test_bad_sleep_timer_does_not_disable_picture(self):
        for key, value in (("sleep_timeout", None), ("sleep_maximum", 99999), ("sleep_minimum", True)):
            old = self.frame[key]
            self.frame[key] = value
            await self.refresh()
            self.assertFalse(self.co.sleep_available)
            self.assertTrue(self.co.direct_available)
            self.frame[key] = old

    async def test_unknown_stale_and_unrelated_signal_prohibit_presets(self):
        for reason in ("missing", "stale", "wrong_source"):
            with self.subTest(reason=reason):
                self.sensor.attributes["source"] = "HDMI1" if reason == "wrong_source" else "HDMI3"
                age = 95 if reason == "stale" else 0
                self.sensor.last_reported = datetime.now(timezone.utc) - timedelta(seconds=age)
                self.co.signal_sensor = None if reason == "missing" else "sensor.format"
                await self.refresh()
                self.assertTrue(self.co.direct_available)
                self.assertFalse(self.co.observation.video_context.known)
                self.assertFalse(self.co.extra_available("auto_light"))
                with self.assertRaises(HAError):
                    await self.co.async_save_preset("Cinema", selected_settings=["backlight"])
        self.client.adjust.assert_not_awaited()

    async def test_signal_specific_presets_survive_reload_and_remain_isolated(self):
        for signal, level in (("sdr", 35), ("Dolby Vision", 80)):
            self.sensor.state = signal
            self.frame["backlight"] = level
            await self.refresh()
            await self.co.async_save_preset("Cinema", selected_settings=["backlight"])
        self.co = self.factory(self.hass, self.client, self.entry)
        await self.co.async_load_presets()
        for signal, level in (("dolby_vision", 80), ("sdr", 35)):
            self.sensor.state = signal
            self.frame["backlight"] = 50
            await self.refresh()
            await self.co.async_apply_preset("Cinema", VideoContext("HDMI3", signal, 51))
            self.assertEqual(self.frame["backlight"], level)
            self.assertEqual(self.co.last_preset_result["applied"], ["backlight"])

    async def test_define_and_remove_inactive_context_without_tv_write(self):
        target = VideoContext("HDMI2", "hdr10", 60)
        await self.co.async_define_preset("Cinema", target, {"backlight": 80})
        self.assertEqual(self.co.presets.get("Cinema", target).values["backlight"], 80)
        self.assertFalse(self.co.preset_names)
        await self.co.async_remove_preset("Cinema", target)
        self.assertEqual(self.co.presets.names(target), ())
        self.client.adjust.assert_not_awaited()

    async def test_auto_light_uses_two_consistent_samples_and_temporary_adjustment(self):
        await self.co.async_run_extra("auto_light", True)
        await self.refresh()
        self.client.adjust.assert_not_awaited()
        await self.refresh()
        self.client.adjust.assert_awaited_once_with(
            "temporary_backlight", 15, input="HDMI3", raw_input="HW17", mode=51, previous=75
        )
        self.frame["screen_on"] = False
        await self.refresh()
        self.assertFalse(self.co.auto_light)

    async def test_ambient_preserves_deadband_and_rechecks_context(self):
        context = VideoContext("HDMI3", "sdr", 51)
        await self.co.async_apply_ambient(context, 77, 5)
        self.client.adjust.assert_not_awaited()
        await self.co.async_apply_ambient(context, 40, 5)
        self.assertEqual(self.frame["backlight"], 40)
        self.sensor.state = "hdr10"
        with self.assertRaises(HAError):
            await self.co.async_apply_ambient(context, 20, 5)
        self.assertEqual(self.frame["backlight"], 40)

    async def test_poll_waits_for_pending_adjustment(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def delayed(*args, **kwargs):
            started.set()
            await release.wait()
            return await self.adjust(*args, **kwargs)

        self.client.adjust.side_effect = delayed
        write = asyncio.create_task(self.co.async_set_picture_value("backlight", 60))
        await asyncio.wait_for(started.wait(), timeout=2)
        poll = asyncio.create_task(self.refresh())
        await asyncio.sleep(0)
        self.client.state.assert_awaited_once()
        release.set()
        await asyncio.gather(write, poll)
        self.assertEqual(self.co.data["values"]["backlight"], 60)
