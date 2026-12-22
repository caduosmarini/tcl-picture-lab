"""Expose audited picture adjustments as native Home Assistant numbers."""

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import LABELS, OPTIONS
from .protocol import SETTINGS
from .sleep_timer import MAX_SECONDS


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if coordinator.writes_enabled:
        numbers = [
            PictureNumber(coordinator, entry.entry_id, key, setting)
            for key, setting in SETTINGS.items() if setting.writable and key not in OPTIONS
        ]
        async_add_entities([*numbers, SleepTimeoutNumber(coordinator, entry.entry_id)])


class SleepTimeoutNumber(CoordinatorEntity, NumberEntity):
    _attr_name = "Repouso por inatividade"
    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_step = 1

    def __init__(self, coordinator, entry_id):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_sleep_timeout"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self):
        return super().available and self.coordinator.sleep_available

    @property
    def native_value(self):
        timer = self.coordinator.data["sleep_timer"]
        return timer.seconds if timer else None

    @property
    def native_min_value(self):
        timer = self.coordinator.data["sleep_timer"]
        return timer.minimum if timer else 60

    @property
    def native_max_value(self):
        timer = self.coordinator.data["sleep_timer"]
        return timer.maximum if timer else MAX_SECONDS

    async def async_set_native_value(self, value):
        if type(value) not in (float, int) or (isinstance(value, float) and not value.is_integer()):
            raise HomeAssistantError("Informe o tempo de repouso em segundos inteiros.")
        await self.coordinator.async_set_sleep_timeout(int(value))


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
