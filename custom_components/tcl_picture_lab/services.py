"""Administrative actions for picture presets and panel lighting."""

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .const import DOMAIN
from .context import SIGNALS, SOURCES, ContextError, VideoContext
from .source_probe import ambient_backlight

DEVICE = vol.Required("device_id")
NAME = vol.Required("name")
CONTEXT = {
    vol.Required("source"): vol.In(sorted(SOURCES - {"unknown"})),
    vol.Required("signal"): vol.In(sorted(SIGNALS - {"unknown"})),
    vol.Required("picture_mode"): vol.All(int, vol.Range(min=0)),
    vol.Optional("app"): cv.string,
}


def _coordinator(hass, device_id):
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        for entry_id in device.config_entries:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry and entry.domain == DOMAIN and entry.state == ConfigEntryState.LOADED:
                return entry.runtime_data
    raise HomeAssistantError("Selecione um dispositivo TCL Picture Lab configurado.")


def _context(data):
    try:
        context = VideoContext(data["source"], data["signal"], data["picture_mode"], data.get("app"))
        if not context.known:
            raise ContextError("Informe o contexto completo.")
        return context
    except (ValueError, ContextError) as error:
        raise HomeAssistantError(str(error)) from error


def _temporary_level(value):
    # Python treats bool as a subclass of int. Never map a toggle to level 0 or 1.
    if type(value) is not int or not 0 <= value <= 100:
        raise vol.Invalid("Informe um nível de iluminação inteiro entre 0 e 100.")
    return value


def register_services(hass):
    async def save(call):
        coordinator = _coordinator(hass, call.data["device_id"])
        await coordinator.async_save_preset(call.data["name"], call.data["replace"], call.data.get("settings"))

    async def remove(call):
        coordinator = _coordinator(hass, call.data["device_id"])
        await coordinator.async_remove_preset(call.data["name"], _context(call.data))

    async def define(call):
        coordinator = _coordinator(hass, call.data["device_id"])
        values = {key: call.data[key] for key in ("backlight", "contrast", "dynamic_contrast", "color_space") if key in call.data}
        await coordinator.async_define_preset(call.data["name"], _context(call.data), values, call.data["replace"])

    async def apply(call):
        coordinator = _coordinator(hass, call.data["device_id"])
        await coordinator.async_apply_preset(call.data["name"], _context(call.data))

    async def temporary_backlight(call):
        coordinator = _coordinator(hass, call.data["device_id"])
        await coordinator.async_run_extra("temporary_backlight", call.data["level"])

    async def ambient(call):
        coordinator = _coordinator(hass, call.data["device_id"])
        data = call.data
        sensor = hass.states.get(data["lux_sensor"])
        if sensor is None or sensor.attributes.get("unit_of_measurement") not in ("lx", "lux"):
            raise HomeAssistantError("O sensor selecionado precisa fornecer iluminância em lux.")
        try:
            level = ambient_backlight(float(sensor.state), dark_lux=data["dark_lux"],
                                      bright_lux=data["bright_lux"], low=data["low"], high=data["high"])
        except ValueError as error:
            raise HomeAssistantError("Leitura ou curva de iluminância inválida.") from error
        await coordinator.async_apply_ambient(_context(data), level, data["min_change"])

    async_register_admin_service(hass, DOMAIN, "save_preset", save, vol.Schema({
        DEVICE: cv.string, NAME: cv.string, vol.Optional("replace", default=False): cv.boolean,
        vol.Optional("settings"): vol.All(cv.ensure_list, [cv.string]),
    }))
    async_register_admin_service(hass, DOMAIN, "remove_preset", remove, vol.Schema({DEVICE: cv.string, NAME: cv.string, **CONTEXT}))
    async_register_admin_service(hass, DOMAIN, "define_preset", define, vol.Schema({
        DEVICE: cv.string, NAME: cv.string, **CONTEXT,
        vol.Optional("replace", default=False): cv.boolean,
        vol.Optional("backlight"): vol.All(int, vol.Range(min=0, max=100)),
        vol.Optional("contrast"): vol.All(int, vol.Range(min=0, max=100)),
        vol.Optional("dynamic_contrast"): vol.All(int, vol.Range(min=0, max=2)),
        vol.Optional("color_space"): vol.All(int, vol.Range(min=0, max=3)),
    }))
    async_register_admin_service(hass, DOMAIN, "apply_preset", apply, vol.Schema({DEVICE: cv.string, NAME: cv.string, **CONTEXT}))
    async_register_admin_service(hass, DOMAIN, "temporary_backlight", temporary_backlight, vol.Schema({
        DEVICE: cv.string, vol.Required("level"): _temporary_level,
    }))
    async_register_admin_service(hass, DOMAIN, "ambient_backlight", ambient, vol.Schema({
        DEVICE: cv.string, **CONTEXT,
        vol.Required("lux_sensor"): cv.entity_id,
        vol.Optional("dark_lux", default=5): vol.Coerce(float),
        vol.Optional("bright_lux", default=300): vol.Coerce(float),
        vol.Optional("low", default=15): vol.All(int, vol.Range(min=0, max=100)),
        vol.Optional("high", default=80): vol.All(int, vol.Range(min=0, max=100)),
        vol.Optional("min_change", default=5): vol.All(int, vol.Range(min=1, max=100)),
    }))
