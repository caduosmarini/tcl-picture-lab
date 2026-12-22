"""Check the sleep timeout number through the HA platform entry point offline."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from test_adb_recovery import CoordinatorEntityStub
from test_coordinator import HAError


class SleepTimeoutTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        modules = {
            "homeassistant.components.number": SimpleNamespace(
                NumberEntity=object,
                NumberMode=SimpleNamespace(SLIDER="slider", BOX="box"),
                NumberDeviceClass=SimpleNamespace(DURATION="duration"),
            ),
            "homeassistant.const": SimpleNamespace(
                UnitOfTime=SimpleNamespace(SECONDS="s"),
                EntityCategory=SimpleNamespace(CONFIG="config"),
            ),
            "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=HAError),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(
                CoordinatorEntity=CoordinatorEntityStub,
            ),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.platform = importlib.import_module("custom_components.tcl_picture_lab.number")
        timer = SimpleNamespace(seconds=1139, minimum=600, maximum=43200)
        self.coordinator = SimpleNamespace(
            device_info={},
            writes_enabled=True,
            sleep_available=True,
            data={"sleep_timer": timer},
            async_set_sleep_timeout=AsyncMock(),
        )

    async def sleep_entities(self):
        entry = SimpleNamespace(entry_id="test_entry", runtime_data=self.coordinator)
        entities = []
        await self.platform.async_setup_entry(None, entry, entities.extend)
        return [entity for entity in entities if isinstance(entity, self.platform.SleepTimeoutNumber)]

    async def test_write_permission_required_for_setup(self):
        self.coordinator.writes_enabled = False
        self.assertEqual(await self.sleep_entities(), [])

    async def test_timeout_uses_device_value_and_limits_in_seconds(self):
        (timer,) = await self.sleep_entities()
        self.assertEqual(timer._attr_native_unit_of_measurement, "s")
        self.assertEqual(timer._attr_device_class, "duration")
        self.assertEqual(timer._attr_mode, "box")
        self.assertEqual(timer._attr_entity_category, "config")
        self.assertTrue(timer.available)
        self.assertEqual(timer.native_value, 1139)
        self.assertEqual(timer.native_min_value, 600)
        self.assertEqual(timer.native_max_value, 43200)

        self.coordinator.data["sleep_timer"] = SimpleNamespace(seconds=1800, minimum=1200, maximum=21600)
        self.assertEqual(timer.native_value, 1800)
        self.assertEqual(timer.native_min_value, 1200)
        self.assertEqual(timer.native_max_value, 21600)

        self.coordinator.sleep_available = False
        self.coordinator.data["sleep_timer"] = None
        self.assertFalse(timer.available)
        self.assertIsNone(timer.native_value)

    async def test_timeout_accepts_only_whole_seconds(self):
        (timer,) = await self.sleep_entities()
        setter = self.coordinator.async_set_sleep_timeout
        for invalid in (1800.5, True, False):
            with self.subTest(value=invalid), self.assertRaises(HAError):
                await timer.async_set_native_value(invalid)
        setter.assert_not_awaited()
        await timer.async_set_native_value(1800.0)
        setter.assert_awaited_once_with(1800)
        self.assertIs(type(setter.await_args.args[0]), int)
