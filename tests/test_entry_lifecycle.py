"""Exercise config entry setup and unload with fake HA registries and services."""

import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.tcl_picture_lab import PLATFORMS, async_setup_entry, async_unload_entry
from custom_components.tcl_picture_lab.const import (
    CONF_ADB_ENTITY,
    CONF_ADB_ENTRY_ID,
    CONF_ADB_UNIQUE_ID,
    CONF_ENABLE_WRITES,
)
from custom_components.tcl_picture_lab.transport import TransportError


class EntryLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_setup_binds_adb_identity_and_unloads_platforms(self):
        entity_id = "media_player.test_adb"
        entity = SimpleNamespace(platform="androidtv", unique_id="test-tv", config_entry_id="test-entry")
        registry = SimpleNamespace(async_get=MagicMock(return_value=entity))
        helpers = ModuleType("homeassistant.helpers")
        helpers.entity_registry = SimpleNamespace(async_get=MagicMock(return_value=registry))
        coordinator = SimpleNamespace(
            async_load_presets=AsyncMock(),
            async_config_entry_first_refresh=AsyncMock(),
        )
        make_coordinator = MagicMock(return_value=coordinator)
        hass = SimpleNamespace(
            services=SimpleNamespace(async_call=AsyncMock(return_value={entity_id: {"adb_response": "G08"}})),
            config_entries=SimpleNamespace(
                async_forward_entry_setups=AsyncMock(),
                async_unload_platforms=AsyncMock(return_value=True),
            ),
        )
        entry = SimpleNamespace(
            data={
                CONF_ADB_ENTITY: entity_id,
                CONF_ADB_UNIQUE_ID: entity.unique_id,
                CONF_ADB_ENTRY_ID: entity.config_entry_id,
                CONF_ENABLE_WRITES: True,
            },
            options={CONF_ENABLE_WRITES: False},
        )
        modules = {
            "homeassistant": ModuleType("homeassistant"),
            "homeassistant.helpers": helpers,
            "custom_components.tcl_picture_lab.coordinator": SimpleNamespace(PictureCoordinator=make_coordinator),
        }
        with patch.dict(sys.modules, modules):
            self.assertTrue(await async_setup_entry(hass, entry))

        self.assertIs(entry.runtime_data, coordinator)
        coordinator.async_load_presets.assert_awaited_once()
        coordinator.async_config_entry_first_refresh.assert_awaited_once()
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(entry, PLATFORMS)
        _, controller, enable_writes, selected_entity, _, probe = make_coordinator.call_args.args
        self.assertFalse(enable_writes)
        self.assertEqual(selected_entity, entity_id)

        shell = probe.shell
        self.assertIs(controller.shell, shell)
        self.assertEqual(await shell("getprop ro.product.device"), "G08")
        entity.unique_id = "another-tv"
        with self.assertRaises(TransportError):
            await shell("getprop ro.product.device")
        hass.services.async_call.assert_awaited_once()

        self.assertTrue(await async_unload_entry(hass, entry))
        hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, PLATFORMS)


if __name__ == "__main__":
    unittest.main()
