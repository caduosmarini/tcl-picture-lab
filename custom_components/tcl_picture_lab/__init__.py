"""TCL Picture Lab via the private Android panel."""
PLATFORMS = ["binary_sensor", "button", "number", "select", "sensor", "switch"]


async def async_setup_entry(hass, entry):
    from homeassistant.exceptions import ConfigEntryAuthFailed
    from .bridge import BridgeClient
    from .coordinator import PictureCoordinator

    if not entry.data.get("password") or not entry.data.get("host"):
        raise ConfigEntryAuthFailed("Configure o endereço e a senha do app Picture Lab.")
    client = BridgeClient(hass, entry.data["host"], entry.data["port"], entry.data["password"])
    coordinator = PictureCoordinator(hass, client, entry)
    entry.runtime_data = coordinator
    await coordinator.async_load_presets()
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_setup(hass, config):
    from .services import register_services

    register_services(hass)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
