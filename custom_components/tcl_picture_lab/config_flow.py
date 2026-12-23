"""Configure the HTTP panel running on a TCL TV."""

from ipaddress import IPv4Address, IPv4Network

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.helpers import selector

from .bridge import AuthError, BridgeClient, BridgeError
from .const import CONF_SIGNAL_SENSOR, DOMAIN

_ALLOW_WRITES = "allow_writes"
_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _valid_host(host: str) -> bool:
    """Match the Android panel's private IPv4 binding before sending credentials."""
    try:
        address = IPv4Address(host)
    except ValueError:
        return False
    return any(address in network for network in _NETWORKS)


class TCLPictureConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Keep old entry IDs when switching from an earlier release."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        return await self._configure("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self._configure(
            "reconfigure", user_input, self._get_reconfigure_entry()
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return await self._configure(
            "reauth_confirm", user_input, self._get_reauth_entry()
        )

    async def _configure(self, step, user_input, entry=None):
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            password = user_input[CONF_PASSWORD]
            if not _valid_host(host):
                errors[CONF_HOST] = "invalid_host"
            elif not password or len(password.encode("utf-8")) > 512:
                errors[CONF_PASSWORD] = "invalid_auth"
            else:
                try:
                    await BridgeClient(self.hass, host, port, password).state()
                except AuthError:
                    errors[CONF_PASSWORD] = "invalid_auth"
                except BridgeError:
                    errors["base"] = "cannot_connect"
                else:
                    # The panel has no permanent device identifier. An IP can
                    # change, so it is only used to reject duplicate endpoints.
                    if any(
                        other is not entry
                        and other.data.get(CONF_HOST) == host
                        and other.data.get(CONF_PORT) == port
                        for other in self._async_current_entries()
                    ):
                        return self.async_abort(reason="already_configured")
                    data = {
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_PASSWORD: password,
                        _ALLOW_WRITES: user_input[_ALLOW_WRITES],
                    }
                    if user_input.get(CONF_SIGNAL_SENSOR):
                        data[CONF_SIGNAL_SENSOR] = user_input[CONF_SIGNAL_SENSOR]
                    if entry is not None:
                        return self.async_update_reload_and_abort(
                            entry, data=data, options={}
                        )
                    return self.async_create_entry(title="TCL Picture Lab", data=data)

        values = user_input or (entry.data if entry is not None else {})
        signal = values.get(CONF_SIGNAL_SENSOR)
        if user_input is None and entry is not None:
            signal = entry.options.get(CONF_SIGNAL_SENSOR, signal)
        # Never include existing or failed passwords in a form response.
        fields = {
            vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=values.get(CONF_PORT, 8787)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(CONF_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Required(_ALLOW_WRITES, default=values.get(_ALLOW_WRITES, False)): bool,
            vol.Optional(CONF_SIGNAL_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
        }
        schema = vol.Schema(fields)
        if signal:
            # Suggest the existing sensor without making it impossible to clear.
            schema = self.add_suggested_values_to_schema(
                schema, {CONF_SIGNAL_SENSOR: signal}
            )
        return self.async_show_form(
            step_id=step, errors=errors, data_schema=schema
        )
