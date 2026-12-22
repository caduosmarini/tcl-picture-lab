"""Read-only display values and firmware verification state."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import LABELS
from .protocol import SETTINGS


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = [PictureStatus(coordinator, entry.entry_id)]
    entities.extend(ContextSensor(coordinator, entry.entry_id, key, label)
                    for key, label in (("source", "Entrada ativa"), ("signal", "Sinal ativo"), ("app", "Aplicativo ativo")))
    entities.extend(
        PictureSensor(coordinator, entry.entry_id, key)
        for key, setting in SETTINGS.items()
        if not setting.writable or not coordinator.writes_enabled
    )
    async_add_entities(entities)


class PictureSensor(CoordinatorEntity, SensorEntity):
    _attr_icon = "mdi:television"
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id, key):
        super().__init__(coordinator)
        self.key = key
        self._attr_name = LABELS.get(key, key)
        self._attr_unique_id = f"{entry_id}_{key}_reading"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self):
        return super().available and self.key in self.coordinator.data["values"]

    @property
    def native_value(self):
        return self.coordinator.data["values"].get(self.key)


class PictureStatus(CoordinatorEntity, SensorEntity):
    _attr_name = "Diagnóstico"
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry_id):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_diagnosis"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self):
        return self.coordinator.data["status"][:255]

    @property
    def extra_state_attributes(self):
        observation = self.coordinator.observation
        return {
            "adb_entity_id": self.coordinator.data["adb_entity_id"],
            "adb_entity_state": self.coordinator.data["adb_entity_state"],
            "screen_confirmed_on": self.coordinator.data["screen_confirmed_on"],
            "display_jar_sha256": self.coordinator.data["fingerprint"],
            "writes_enabled": self.coordinator.writes_enabled,
            "raw_input": observation.input.raw_input if observation else None,
            "context_verified": bool(observation and observation.video_context.known),
            "confirmed_readings": list(self.coordinator.data["values"]),
            "documented_writes": [key for key, spec in self.coordinator.controller.profile.settings.items() if spec.writable],
            "unverified_controls": ["picture_mode", "black_level", "hue", "saturation", "sharpness", "color_temperature", "blue_light_filter", "hdr", "local_dimming", "motion", "native_adaptive_brightness", "screen_only"],
            "matching_presets": list(self.coordinator.preset_names),
            "saved_preset_contexts": [{"name": item["name"], **item["context"]} for item in self.coordinator.presets.to_data()["presets"]],
            "last_preset_result": self.coordinator.last_preset_result,
        }


class ContextSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:television"

    def __init__(self, coordinator, entry_id, key, label):
        super().__init__(coordinator)
        self.key = key
        self._attr_name = label
        self._attr_unique_id = f"{entry_id}_{key}_context"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self):
        observation = self.coordinator.observation
        return getattr(observation.video_context, self.key) if observation else None

    @property
    def extra_state_attributes(self):
        observation = self.coordinator.observation
        return {"raw_input": observation.input.raw_input} if observation and self.key == "source" else {}
