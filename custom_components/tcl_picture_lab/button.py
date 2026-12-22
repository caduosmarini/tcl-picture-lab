"""Expose opt-in TCL shortcuts as Home Assistant buttons."""

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity


_BUTTONS = {
    "picture_menu": ("Abrir ajustes de imagem", "mdi:television"),
    "sound_menu": ("Abrir ajustes de som", "mdi:volume-high"),
    "advanced_sound_menu": ("Abrir outros ajustes de som", "mdi:tune"),
    "cec_menu": ("Abrir ajustes HDMI-CEC", "mdi:video-input-hdmi"),
    "caption_menu": ("Abrir ajustes de legendas", "mdi:closed-caption"),
    "audio_only": ("Solicitar modo somente áudio", "mdi:music-note"),
    "equalizer_menu": ("Abrir equalizador", "mdi:equalizer"),
}


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if coordinator.writes_enabled:
        async_add_entities(ShortcutButton(coordinator, entry.entry_id, key) for key in _BUTTONS)


class ShortcutButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id, key):
        super().__init__(coordinator)
        self.key = key
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = coordinator.device_info
        self._attr_name, self._attr_icon = _BUTTONS[key]

    @property
    def available(self):
        return super().available and self.coordinator.extra_available(self.key)

    async def async_press(self):
        await self.coordinator.async_run_extra(self.key)
