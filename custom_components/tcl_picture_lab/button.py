"""Retire the settings shortcuts from earlier releases without creating buttons."""

from homeassistant.helpers import entity_registry as er

from .const import DOMAIN


# Keep the original unique ID suffixes independent of user-defined entity names.
_RETIRED = (
    "picture_menu", "sound_menu", "advanced_sound_menu", "cec_menu",
    "caption_menu", "audio_only", "equalizer_menu",
)


async def async_setup_entry(hass, entry, async_add_entities):
    """Remove only the retired buttons owned by this TCL Picture Lab entry."""
    registry = er.async_get(hass)
    for key in _RETIRED:
        unique_id = f"{entry.entry_id}_{key}"
        entity_id = registry.async_get_entity_id("button", DOMAIN, unique_id)
        if not entity_id or not entity_id.startswith("button."):
            continue
        entity = registry.async_get(entity_id)
        if (entity and entity.platform == DOMAIN and entity.config_entry_id == entry.entry_id
                and entity.unique_id == unique_id):
            registry.async_remove(entity_id)
