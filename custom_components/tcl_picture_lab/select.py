"""Expose documented enumerated settings as native select entities."""

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import LABELS, OPTIONS
from .extra_entities import selects


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if coordinator.writes_enabled:
        entities = [
            PictureSelect(coordinator, entry.entry_id, key, labels)
            for key, labels in OPTIONS.items()
        ]
        entities.append(PresetSelect(coordinator, entry.entry_id))
        entities.extend(selects(coordinator, entry.entry_id))
        async_add_entities(entities)


class PictureSelect(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id, key, labels):
        super().__init__(coordinator)
        self.key = key
        self.labels = labels
        self._attr_name = LABELS[key]
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = coordinator.device_info
        self._attr_options = list(labels.values())

    @property
    def available(self):
        return super().available and self.coordinator.direct_available and self.current_option is not None

    @property
    def current_option(self):
        return self.labels.get(self.coordinator.data["values"].get(self.key))

    async def async_select_option(self, option):
        for value, label in self.labels.items():
            if option == label:
                await self.coordinator.async_set_picture_value(self.key, value)
                return
        raise HomeAssistantError("Opção de imagem desconhecida.")


class PresetSelect(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_name = "Perfil da entrada atual"

    def __init__(self, coordinator, entry_id):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_active_preset"
        self._attr_device_info = coordinator.device_info

    @property
    def options(self):
        return list(self.coordinator.preset_names)

    @property
    def available(self):
        return super().available and self.coordinator.direct_available and bool(self.options)

    @property
    def current_option(self):
        observation = self.coordinator.observation
        if observation is None:
            return None
        context = observation.video_context
        values = self.coordinator.data["values"]
        for name in self.options:
            preset = self.coordinator.presets.get(name, context)
            if all(values.get(setting) == value for setting, value in preset.values.items()):
                return name
        return None

    async def async_select_option(self, option):
        if option not in self.options:
            raise HomeAssistantError("O perfil não pertence ao contexto atual.")
        await self.coordinator.async_apply_preset(option)
