"""Home Assistant integration for an audited TCL picture-service profile."""

PLATFORMS = ["number", "select", "sensor"]


async def async_setup_entry(hass, entry):
    from datetime import datetime, timezone
    from homeassistant.helpers import entity_registry as er

    from .const import CONF_ADB_ENTITY, CONF_ADB_ENTRY_ID, CONF_ADB_UNIQUE_ID, CONF_ENABLE_WRITES, CONF_INPUT_MAP, CONF_SIGNAL_SENSOR
    from .coordinator import PictureCoordinator
    from .protocol import PictureController, REFERENCE_PROFILE
    from .transport import HomeAssistantADB
    from .source_probe import SourceProbe, parse_input_map

    entity_id = entry.data[CONF_ADB_ENTITY]

    def identity_check():
        entity = er.async_get(hass).async_get(entity_id)
        return bool(
            entity
            and entity.platform == "androidtv"
            and entity.unique_id == entry.data[CONF_ADB_UNIQUE_ID]
            and entity.config_entry_id == entry.data[CONF_ADB_ENTRY_ID]
        )

    shell = HomeAssistantADB(hass, entity_id, identity_check)

    async def signal_provider(source, raw_input):
        entity = entry.options.get(CONF_SIGNAL_SENSOR)
        state = hass.states.get(entity) if entity else None
        if state is None or (datetime.now(timezone.utc) - getattr(state, "last_reported", state.last_updated)).total_seconds() > 120:
            return None
        reported_source = state.attributes.get("source")
        if reported_source is not None and reported_source not in (source, raw_input):
            return None
        return state.state

    coordinator = PictureCoordinator(
        hass,
        PictureController(shell, REFERENCE_PROFILE),
        entry.options.get(CONF_ENABLE_WRITES, entry.data.get(CONF_ENABLE_WRITES, False)),
        entity_id,
        entry,
        SourceProbe(shell, parse_input_map(entry.options.get(CONF_INPUT_MAP, "{}")), signal_provider),
    )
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
