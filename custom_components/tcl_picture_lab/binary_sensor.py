"""Expose the active input and HDMI links from the coordinator snapshot."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .extra_entities import binary_sensors


SOURCE_NAMES = {
    "HDMI1": "HDMI 1 ativa",
    "HDMI2": "HDMI 2 ativa",
    "HDMI3": "HDMI 3 ativa",
    "HDMI4": "HDMI 4 ativa",
    "tv": "TV ao vivo ativa",
    "apps": "Aplicativos ativos",
}


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = [ActiveSource(coordinator, entry.entry_id, source) for source in SOURCE_NAMES]
    entities.extend(binary_sensors(coordinator, entry.entry_id))
    async_add_entities(entities)


class ActiveSource(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id, source):
        super().__init__(coordinator)
        self.source = source
        self._attr_name = SOURCE_NAMES[source]
        self._attr_unique_id = f"{entry_id}_active_source_{source.lower()}"
        self._attr_device_info = coordinator.device_info
        self._attr_icon = "mdi:video-input-hdmi" if source.startswith("HDMI") else "mdi:television"

    @property
    def available(self):
        observation = self.coordinator.observation
        return bool(
            super().available and self.coordinator.panel_active
            and observation and observation.current_identified
            and observation.input.source in SOURCE_NAMES
            and "picture_mode" in self.coordinator.data["values"]
        )

    @property
    def is_on(self):
        if not self.available:
            return None
        return self.coordinator.observation.input.source == self.source
