"""Check registration and dispatch of the temporary backlight admin action offline."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from custom_components.tcl_picture_lab.const import DOMAIN


class TemporaryBacklightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Capture the real field validator and callback without needing HA or Voluptuous.
        vol = Mock(Invalid=ValueError)
        vol.Required.side_effect = lambda key: ("required", key)
        vol.Schema.side_effect = lambda fields: fields
        register = Mock()
        registry = Mock()
        cv = Mock(string=str)
        modules = {
            "voluptuous": vol,
            "homeassistant.config_entries": SimpleNamespace(
                ConfigEntryState=SimpleNamespace(LOADED="loaded"),
            ),
            "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=RuntimeError),
            "homeassistant.helpers": SimpleNamespace(
                config_validation=cv, device_registry=SimpleNamespace(async_get=lambda hass: registry),
            ),
            "homeassistant.helpers.service": SimpleNamespace(async_register_admin_service=register),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        services = importlib.import_module("custom_components.tcl_picture_lab.services")
        self.run_extra = AsyncMock()
        self.entry = SimpleNamespace(
            domain=DOMAIN, state="loaded", runtime_data=SimpleNamespace(async_run_extra=self.run_extra),
        )
        self.hass = Mock()
        self.hass.config_entries.async_get_entry.return_value = self.entry
        registry.async_get.side_effect = {"tv": SimpleNamespace(config_entries=["entry"])}.get
        services.register_services(self.hass)
        [(self.handler, schema)] = [
            item.args[3:] for item in register.call_args_list
            if item.args[:3] == (self.hass, DOMAIN, "temporary_backlight")
        ]
        self.assertEqual(set(schema), {("required", "device_id"), ("required", "level")})
        self.assertIs(schema["required", "device_id"], str)
        self.validate = schema["required", "level"]

    async def test_integer_limits_and_dispatch(self):
        for level in (0, 48, 100):
            data = {"device_id": "tv", "level": self.validate(level)}
            await self.handler(SimpleNamespace(data=data))
        self.hass.config_entries.async_get_entry.assert_called_with("entry")
        self.assertEqual(self.run_extra.await_args_list, [
            call("temporary_backlight", level) for level in (0, 48, 100)
        ])

    def test_rejects_booleans_non_integers_and_out_of_range(self):
        for value in (False, True, None, "20", 20.0, 20.5, -1, 101):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.validate(value)
        self.run_extra.assert_not_awaited()

    async def test_unknown_device_or_unloaded_entry_cannot_run(self):
        with self.assertRaises(RuntimeError):
            await self.handler(SimpleNamespace(data={"device_id": "unknown", "level": 20}))
        self.entry.state = "not_loaded"
        with self.assertRaises(RuntimeError):
            await self.handler(SimpleNamespace(data={"device_id": "tv", "level": 20}))
        self.run_extra.assert_not_awaited()
