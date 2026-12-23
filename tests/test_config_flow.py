"""Exercise the panel config flow with lightweight form and HA adapters."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


class FakeConfigFlow:
    def __init_subclass__(cls, *, domain):
        cls.domain = domain

    def async_show_form(self, **kwargs):
        return kwargs

    def add_suggested_values_to_schema(self, schema, suggested):
        return {**schema, "suggested": suggested}


def load_flow():
    """Load only the flow under test without requiring a full HA installation."""
    vol = MagicMock()
    vol.Required.side_effect = lambda name, **kw: (name, kw.get("default"))
    vol.Optional.side_effect = lambda name: (name, "optional")
    vol.Schema.side_effect = lambda fields: fields
    modules = {
        "voluptuous": vol,
        "homeassistant": SimpleNamespace(config_entries=SimpleNamespace(ConfigFlow=FakeConfigFlow)),
        "homeassistant.helpers": SimpleNamespace(selector=MagicMock()),
        "homeassistant.const": SimpleNamespace(CONF_HOST="host", CONF_PORT="port", CONF_PASSWORD="password"),
    }
    path = Path(__file__).resolve().parents[1] / "custom_components/tcl_picture_lab/config_flow.py"
    spec = spec_from_file_location("custom_components.tcl_picture_lab.config_flow", path)
    module = module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class PanelFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        module = load_flow()
        self.state = AsyncMock(return_value={"online": True})
        self.auth_error = module.AuthError
        module.BridgeClient = MagicMock(return_value=SimpleNamespace(state=self.state))
        self.flow = module.TCLPictureConfigFlow()
        self.flow.hass = object()
        self.entry = SimpleNamespace(
            data={"adb_entity": "media_player.legacy"},
            options={"signal_sensor": "sensor.format", "enable_writes": True},
            unique_id="legacy",
        )
        self.flow._get_reconfigure_entry = self.flow._get_reauth_entry = lambda: self.entry
        self.flow._async_current_entries = lambda: [self.entry]
        self.flow.async_update_reload_and_abort = lambda entry, **kwargs: (entry, kwargs)
        self.flow.async_create_entry = lambda **kwargs: kwargs
        self.flow.async_abort = lambda reason: reason
        self.data = dict(host="192.168.1.123", port=8787, password="fake input", allow_writes=False)

    async def test_sensor_optional_and_read_only_by_default(self):
        schema = (await self.flow.async_step_user())["data_schema"]
        self.assertIn(("signal_sensor", "optional"), schema)
        self.assertIn(("allow_writes", False), schema)
        result = await self.flow.async_step_user(self.data)
        self.assertEqual(result["data"], self.data)

    async def test_legacy_reauth_suggests_sensor_then_replaces_legacy_settings(self):
        schema = (await self.flow.async_step_reauth(self.entry.data))["data_schema"]
        self.assertEqual(schema["suggested"], {"signal_sensor": "sensor.format"})
        self.assertIn(("allow_writes", False), schema)
        data = dict(self.data, signal_sensor="sensor.format")
        entry, updates = await self.flow.async_step_reauth_confirm(data)
        self.assertIs(entry, self.entry)
        self.assertEqual(updates, {"data": data, "options": {}})

    async def test_reconfigure_can_remove_existing_sensor_without_returning_password(self):
        self.entry.data = dict(self.data, signal_sensor="sensor.current")
        self.entry.options = {}
        schema = (await self.flow.async_step_reconfigure())["data_schema"]
        self.assertEqual(schema["suggested"], {"signal_sensor": "sensor.current"})
        self.assertNotIn(self.data["password"], repr(schema))
        _, updates = await self.flow.async_step_reconfigure(self.data)
        self.assertNotIn("signal_sensor", updates["data"])

    async def test_invalid_auth_does_not_reveal_secret_or_restore_removed_sensor(self):
        self.state.side_effect = self.auth_error()
        result = await self.flow.async_step_reconfigure(self.data)
        self.assertEqual(result["errors"], {"password": "invalid_auth"})
        self.assertNotIn("suggested", result["data_schema"])
        self.assertNotIn(self.data["password"], repr(result))

    async def test_invalid_host_never_contacts_endpoint(self):
        for host in ("127.0.0.1", "198.51.100.1", "https://example.org", "169.254.0.1"):
            result = await self.flow.async_step_user(dict(self.data, host=host))
            self.assertEqual(result["errors"], {"host": "invalid_host"})
        self.state.assert_not_awaited()

    async def test_existing_endpoint_cannot_be_added_twice(self):
        self.entry.data = self.data
        self.assertEqual(await self.flow.async_step_user(self.data), "already_configured")
