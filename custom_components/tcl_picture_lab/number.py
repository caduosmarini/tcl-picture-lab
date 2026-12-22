"""Expose audited picture adjustments as native Home Assistant numbers."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import LABELS, OPTIONS
from .protocol import SETTINGS


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if coordinator.writes_enabled:
        async_add_entities(
            PictureNumber(coordinator, entry.entry_id, key, setting)
            for key, setting in SETTINGS.items() if setting.writable and key not in OPTIONS
        )


class PictureNumber(CoordinatorEntity, NumberEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:television"
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1

    def __init__(self, coordinator, entry_id, key, setting):
        super().__init__(coordinator)
        self.key = key
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_name = LABELS.get(key, key)
        self._attr_device_info = coordinator.device_info
        self._attr_native_min_value = setting.minimum
        self._attr_native_max_value = setting.maximum

    @property
    def available(self):
        return super().available and self.coordinator.direct_available and self.key in self.coordinator.data["values"]

    @property
    def native_value(self):
        return self.coordinator.data["values"].get(self.key)

    async def async_set_native_value(self, value):
        if type(value) not in (int, float) or (isinstance(value, float) and not value.is_integer()):
            raise HomeAssistantError("O ajuste precisa ser um número inteiro.")
        await self.coordinator.async_set_picture_value(self.key, int(value))
