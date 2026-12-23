"""Run entry setup and unload with the real BridgeClient and a simulated HA session."""

import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components.tcl_picture_lab import PLATFORMS, async_setup_entry, async_unload_entry
from custom_components.tcl_picture_lab.bridge import BridgeClient, BridgeError
from test_adb_recovery import FakeClientError, Response


class ConfigEntryAuthFailed(Exception):
    """Home Assistant reauthentication request."""


class EntryLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.order = []
        self.session = Mock()
        self.get_session = Mock(return_value=self.session)
        self.entry = SimpleNamespace(
            entry_id="panel",
            data={"host": "192.168.1.25", "port": 8787, "password": "fixture-only"},
            options={"enable_writes": False},
        )
        self.hass = SimpleNamespace(
            config_entries=SimpleNamespace(
                async_forward_entry_setups=AsyncMock(side_effect=lambda *_: self.order.append("platforms")),
                async_unload_platforms=AsyncMock(return_value=True),
            ),
        )

        def make_coordinator(hass, client, entry):
            self.assertIs(hass, self.hass)
            self.assertIs(entry, self.entry)
            self.assertIsInstance(client, BridgeClient)
            coordinator = SimpleNamespace(client=client)

            async def refresh():
                self.order.append("refresh")
                coordinator.data = await client.state()

            coordinator.async_load_presets = AsyncMock(side_effect=lambda: self.order.append("presets"))
            coordinator.async_config_entry_first_refresh = AsyncMock(side_effect=refresh)
            return coordinator

        self.build = Mock(side_effect=make_coordinator)
        self.enterContext(patch.dict(sys.modules, {
            "aiohttp": SimpleNamespace(ClientError=FakeClientError),
            "homeassistant.exceptions": SimpleNamespace(ConfigEntryAuthFailed=ConfigEntryAuthFailed),
            "homeassistant.helpers.aiohttp_client": SimpleNamespace(async_get_clientsession=self.get_session),
            "custom_components.tcl_picture_lab.coordinator": SimpleNamespace(PictureCoordinator=self.build),
        }))

    async def test_setup_uses_shared_session_and_reads_before_forwarding(self):
        self.session.request.return_value = Response()
        self.assertTrue(await async_setup_entry(self.hass, self.entry))
        self.get_session.assert_called_once_with(self.hass)
        self.assertEqual(self.order, ["presets", "refresh", "platforms"])
        self.assertEqual(self.entry.runtime_data.client.host, self.entry.data["host"])
        self.assertEqual(self.entry.runtime_data.data["input"], "HDMI3")
        self.assertEqual(self.session.request.call_count, 1)
        self.hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(self.entry, PLATFORMS)

        self.assertTrue(await async_unload_entry(self.hass, self.entry))
        self.hass.config_entries.async_unload_platforms.assert_awaited_once_with(self.entry, PLATFORMS)
        self.session.close.assert_not_called()

    async def test_legacy_or_incomplete_entry_requires_credentials_before_any_connection(self):
        for data in ({"adb_entity": "media_player.legacy"}, {"host": "192.168.1.25"}, {"password": "fixture-only"}):
            self.entry.data = data
            with self.assertRaises(ConfigEntryAuthFailed):
                await async_setup_entry(self.hass, self.entry)
        self.get_session.assert_not_called()
        self.build.assert_not_called()
        self.hass.config_entries.async_forward_entry_setups.assert_not_awaited()

    async def test_failed_first_refresh_does_not_publish_entities_and_setup_can_recover(self):
        self.session.request.side_effect = [Response(503), Response()]
        with self.assertRaises(BridgeError):
            await async_setup_entry(self.hass, self.entry)
        self.hass.config_entries.async_forward_entry_setups.assert_not_awaited()
        self.assertTrue(await async_setup_entry(self.hass, self.entry))
        self.hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(self.entry, PLATFORMS)
        self.assertEqual(self.session.request.call_count, 2)

    async def test_unload_failure_propagates_without_closing_ha_session(self):
        self.hass.config_entries.async_unload_platforms.return_value = False
        self.assertFalse(await async_unload_entry(self.hass, self.entry))
        self.session.close.assert_not_called()
