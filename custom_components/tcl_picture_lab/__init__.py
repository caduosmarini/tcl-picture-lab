"""Home Assistant integration for an audited TCL picture-service profile."""

PLATFORMS = ["binary_sensor", "button", "number", "select", "sensor", "switch"]


async def async_setup_entry(hass, entry):
    from datetime import datetime, timezone
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.event import async_track_state_change_event

    from .const import CONF_ADB_ENTRY_ID, CONF_ADB_UNIQUE_ID, CONF_ENABLE_WRITES, CONF_INPUT_MAP, CONF_SIGNAL_SENSOR
    from .coordinator import PictureCoordinator
    from .protocol import PictureController, REFERENCE_PROFILE
    from .transport import HomeAssistantADB, TransportError
    from .source_probe import SourceProbe, parse_input_map

    registry = er.async_get(hass)

    def resolve_entity_id():
        entity_id = registry.async_get_entity_id("media_player", "androidtv", entry.data[CONF_ADB_UNIQUE_ID])
        entity = registry.async_get(entity_id) if entity_id else None
        if (
            entity
            and entity.platform == "androidtv"
            and entity.unique_id == entry.data[CONF_ADB_UNIQUE_ID]
            and entity.config_entry_id == entry.data[CONF_ADB_ENTRY_ID]
            and not entity.disabled_by
        ):
            return entity_id
        return None

    shell = HomeAssistantADB(hass, resolve_entity_id)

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
        resolve_entity_id,
        entry,
        SourceProbe(shell, parse_input_map(entry.options.get(CONF_INPUT_MAP, "{}")), signal_provider),
    )
    entry.runtime_data = coordinator
    await coordinator.async_load_presets()
    initial_state = coordinator.adb_state
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    watched_entity_id = None
    unsubscribe_state = None

    async def panel_still_on(snapshot):
        async with coordinator.operation_lock:
            try:
                if not await coordinator.probe.screen_on():
                    return False
            except TransportError:
                return False
            if resolve_entity_id() != snapshot["adb_entity_id"]:
                return False
            if not snapshot["screen_confirmed_on"] or snapshot["adb_entity_state"] != "off":
                # Preserve the next scheduled poll. Only power was checked here.
                coordinator.data = {**snapshot, "screen_confirmed_on": True, "adb_entity_state": "off"}
                coordinator.async_update_listeners()
            return True

    async def refresh_for_state_change(old_state, new_state):
        old_value = old_state.state if old_state else None
        new_value = new_state.state if new_state else None
        old_active = coordinator.state_is_active(old_state)
        new_active = coordinator.state_is_active(new_state)
        if old_value == new_value or (old_active and new_active):
            return

        # Android TV's media session can oscillate during a single HDMI read.
        # The operation already checks power before publishing its snapshot.
        if (old_active and new_value == "off") or (old_value == "off" and new_active):
            if coordinator.operation_lock.locked():
                return
            snapshot = coordinator.data
            if snapshot["values"] and snapshot["adb_entity_id"] == watched_entity_id:
                if new_active and snapshot["screen_confirmed_on"]:
                    return
                if new_value == "off" and await panel_still_on(snapshot):
                    return
        await coordinator.async_request_refresh()

    async def adb_state_changed(event):
        await refresh_for_state_change(event.data["old_state"], event.data["new_state"])

    def bind_state_listener():
        nonlocal watched_entity_id, unsubscribe_state
        current = resolve_entity_id()
        if current == watched_entity_id:
            return False
        if unsubscribe_state is not None:
            unsubscribe_state()
        watched_entity_id = current
        unsubscribe_state = async_track_state_change_event(hass, current, adb_state_changed) if current else None
        return True

    async def registry_changed(event):
        if bind_state_listener():
            await coordinator.async_request_refresh()

    def remove_state_listener():
        if unsubscribe_state is not None:
            unsubscribe_state()

    bind_state_listener()
    entry.async_on_unload(remove_state_listener)
    entry.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, registry_changed))

    # The entity may have changed while the initial refresh/platforms were loading.
    current_state = hass.states.get(watched_entity_id) if watched_entity_id else None
    if watched_entity_id != coordinator.data["adb_entity_id"]:
        await coordinator.async_request_refresh()
    else:
        await refresh_for_state_change(initial_state, current_state)
    return True


async def async_setup(hass, config):
    from .services import register_services

    register_services(hass)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
