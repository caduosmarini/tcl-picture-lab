"""Exercise config entry setup and unload with fake HA registries and services."""

import asyncio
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
        entity = SimpleNamespace(platform="androidtv", unique_id="test-tv", config_entry_id="test-entry", disabled_by=None)
        registry = SimpleNamespace(
            async_get=MagicMock(return_value=entity),
            async_get_entity_id=MagicMock(return_value=entity_id),
        )
        unsubscribe = MagicMock()
        track_state = MagicMock(return_value=unsubscribe)
        helpers = ModuleType("homeassistant.helpers")
        helpers.entity_registry = SimpleNamespace(async_get=MagicMock(return_value=registry), EVENT_ENTITY_REGISTRY_UPDATED="entity_registry_updated")
        coordinator = SimpleNamespace(
            data={"adb_entity_id": entity_id, "adb_entity_state": "off", "values": {}},
            adb_state=SimpleNamespace(state="off"),
            operation_lock=asyncio.Lock(),
            async_load_presets=AsyncMock(),
            async_request_refresh=AsyncMock(),
            state_is_active=lambda state: state is not None and state.state not in ("off", "unavailable", "unknown"),
            async_config_entry_first_refresh=AsyncMock(),
        )
        make_coordinator = MagicMock(return_value=coordinator)
        hass = SimpleNamespace(
            states={entity_id: SimpleNamespace(state="playing")},
            bus=SimpleNamespace(async_listen=MagicMock(return_value=MagicMock())),
            services=SimpleNamespace(async_call=AsyncMock(return_value={entity_id: {"adb_response": "G08"}})),
            config_entries=SimpleNamespace(
                async_forward_entry_setups=AsyncMock(),
                async_unload_platforms=AsyncMock(return_value=True),
            ),
        )
        entry = SimpleNamespace(
            async_on_unload=MagicMock(),
            data={
                CONF_ADB_ENTITY: "media_player.old_adb_id",
                CONF_ADB_UNIQUE_ID: entity.unique_id,
                CONF_ADB_ENTRY_ID: entity.config_entry_id,
                CONF_ENABLE_WRITES: True,
            },
            options={CONF_ENABLE_WRITES: False},
        )
        modules = {
            "homeassistant": ModuleType("homeassistant"),
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.event": SimpleNamespace(async_track_state_change_event=track_state),
            "custom_components.tcl_picture_lab.coordinator": SimpleNamespace(PictureCoordinator=make_coordinator),
        }
        with patch.dict(sys.modules, modules):
            self.assertTrue(await async_setup_entry(hass, entry))

        # The state became active during setup, before listeners were registered.
        coordinator.async_request_refresh.assert_awaited_once()
        coordinator.async_request_refresh.reset_mock()
        self.assertIs(entry.runtime_data, coordinator)
        coordinator.async_load_presets.assert_awaited_once()
        coordinator.async_config_entry_first_refresh.assert_awaited_once()
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(entry, PLATFORMS)
        _, controller, enable_writes, selected_entity, _, probe = make_coordinator.call_args.args
        self.assertFalse(enable_writes)
        self.assertEqual(selected_entity(), entity_id)

        shell = probe.shell
        self.assertIs(controller.shell, shell)
        self.assertEqual(await shell("getprop ro.product.device"), "G08")
        registry.async_get_entity_id.assert_called_with("media_player", "androidtv", "test-tv")
        old_state_callback = track_state.call_args.args[2]
        event = SimpleNamespace(data={"old_state": SimpleNamespace(state="off"), "new_state": SimpleNamespace(state="playing")})
        await old_state_callback(event)
        coordinator.async_request_refresh.assert_awaited_once()
        await old_state_callback(SimpleNamespace(data={"old_state": event.data["new_state"], "new_state": event.data["new_state"]}))
        coordinator.async_request_refresh.assert_awaited_once()

        # Availability events still matter during a read, but oscillating media
        # sessions must not enqueue back-to-back snapshots.
        coordinator.async_request_refresh.reset_mock()
        async with coordinator.operation_lock:
            await old_state_callback(event)
            await old_state_callback(SimpleNamespace(data={
                "old_state": event.data["new_state"], "new_state": event.data["old_state"],
            }))
            coordinator.async_request_refresh.assert_not_awaited()
            await old_state_callback(SimpleNamespace(data={
                "old_state": event.data["old_state"], "new_state": SimpleNamespace(state="unknown"),
            }))
            coordinator.async_request_refresh.assert_awaited_once()

        # The configured display ID is stale; follow the original registry identity.
        renamed = "media_player.renamed_adb"
        registry.async_get_entity_id.return_value = renamed
        await hass.bus.async_listen.call_args.args[1](None)
        self.assertEqual(coordinator.async_request_refresh.await_count, 2)
        unsubscribe.assert_called_once()
        self.assertEqual(track_state.call_args.args[1], renamed)
        hass.services.async_call.return_value = {renamed: {"adb_response": "G08"}}
        self.assertEqual(await shell("getprop ro.product.device"), "G08")
        self.assertEqual(hass.services.async_call.call_args.kwargs["target"], {"entity_id": renamed})
        entity.config_entry_id = "replaced-entry"
        with self.assertRaises(TransportError):
            await shell("getprop ro.product.device")
        entity.config_entry_id = "test-entry"
        entity.disabled_by = "user"
        with self.assertRaises(TransportError):
            await shell("getprop ro.product.device")
        entity.disabled_by = None
        entity.unique_id = "another-tv"
        with self.assertRaises(TransportError):
            await shell("getprop ro.product.device")
        self.assertEqual(hass.services.async_call.await_count, 2)

        self.assertTrue(await async_unload_entry(hass, entry))
        hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, PLATFORMS)
        for call in entry.async_on_unload.call_args_list:
            call.args[0]()
        self.assertEqual(unsubscribe.call_count, 2)


if __name__ == "__main__":
    unittest.main()
