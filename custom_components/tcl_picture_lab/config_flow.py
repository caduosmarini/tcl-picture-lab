"""Configure only an existing Android Debug Bridge entity."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er, selector

from .const import (
    CONF_ADB_ENTITY, CONF_ADB_ENTRY_ID, CONF_ADB_UNIQUE_ID,
    CONF_ENABLE_WRITES, CONF_INPUT_MAP, CONF_SIGNAL_SENSOR, DOMAIN,
)
from .source_probe import parse_input_map


class TCLPictureConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TCLPictureOptionsFlow()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            entity = er.async_get(self.hass).async_get(user_input[CONF_ADB_ENTITY])
            if entity is None or entity.platform != "androidtv" or not entity.config_entry_id:
                errors["base"] = "invalid_adb_entity"
            else:
                await self.async_set_unique_id(f"{entity.config_entry_id}:{entity.unique_id}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="TCL Picture Lab",
                    data={
                        CONF_ADB_ENTITY: entity.entity_id,
                        CONF_ADB_UNIQUE_ID: entity.unique_id,
                        CONF_ADB_ENTRY_ID: entity.config_entry_id,
                        CONF_ENABLE_WRITES: user_input[CONF_ENABLE_WRITES],
                    },
                )
        return self.async_show_form(
            step_id="user",
            errors=errors,
            data_schema=vol.Schema({
                vol.Required(CONF_ADB_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="media_player", integration="androidtv")
                ),
                vol.Required(CONF_ENABLE_WRITES, default=False): bool,
            }),
        )


class TCLPictureOptionsFlow(config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                parse_input_map(user_input[CONF_INPUT_MAP])
            except ValueError:
                errors[CONF_INPUT_MAP] = "invalid_input_map"
            else:
                return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(
            CONF_ENABLE_WRITES, self.config_entry.data.get(CONF_ENABLE_WRITES, False)
        )
        values = self.config_entry.options if user_input is None else user_input
        fields = {
            vol.Required(CONF_ENABLE_WRITES, default=values.get(CONF_ENABLE_WRITES, current)): bool,
            vol.Required(CONF_INPUT_MAP, default=values.get(CONF_INPUT_MAP, "{}")): str,
        }
        fields[vol.Optional(CONF_SIGNAL_SENSOR)] = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))
        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), values),
        )
