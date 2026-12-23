"""Display shared HTTP observations and delegate writes to coordinator guards."""

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .picture_extras import mode_options

_PORTS = {f"HDMI{i}": f"HDMI{i}" for i in range(1, 5)}
AUDIO_ROUTES = {name: name for name in ("ARC/eARC", "Alto-falantes da TV")}
_POWER_FLAGS = {
    "wake_on_play": "Ligar a TV pela reprodução HDMI-CEC",
    "standby_on_sleep": "Colocar dispositivos HDMI-CEC em espera com a TV",
}
_RAW_AUDIO = {
    "sound_mode": "Modo de som",
    "balance": "Balanço",
    "night_mode": "Modo noturno",
    "atmos": "Dolby Atmos",
    "spdif_delay": "Atraso da saída digital",
    **{f"eq{i}": f"Equalizador EQ{i}" for i in range(7)},
}


class _Extra(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id, key, name, kind):
        super().__init__(coordinator)
        self.key = key
        self._attr_unique_id = f"{entry_id}_{key}_{kind}"
        self._attr_device_info = coordinator.device_info
        self._attr_name = name

    @property
    def _value(self):
        return self.coordinator.data.get("extras", {}).get(self.key)


class _Reading(_Extra):
    @property
    def available(self):
        return super().available and self.coordinator.panel_active and self._value is not None


class _Control(_Extra):
    @property
    def available(self):
        return super().available and self.coordinator.extra_available(self.key)

    async def _write(self, value):
        from homeassistant.exceptions import HomeAssistantError

        if not self.available:
            raise HomeAssistantError("Controle indisponível para o estado atual da TV.")
        await self.coordinator.async_run_extra(self.key, value)


def binary_sensors(coordinator, entry_id):
    """Expose links separately from their CEC configuration."""
    from homeassistant.components.binary_sensor import BinarySensorEntity

    class Indicator(_Reading, BinarySensorEntity):
        @property
        def is_on(self):
            return self._value if self.available else None

    labels = {
        "arc": "ARC conectado",
        "earc": "eARC conectado",
        "system_audio": "Áudio do sistema HDMI ativo",
        "cec_available": "HDMI-CEC disponível",
        "cec_enabled": "HDMI-CEC habilitado",
        "volume_control": "Controle de volume por HDMI-CEC habilitado",
    }
    if not coordinator.writes_enabled:
        labels.update(_POWER_FLAGS)
    return [Indicator(coordinator, entry_id, key, name, "indicator") for key, name in labels.items()]


def sensors(coordinator, entry_id):
    """Only confirmed, physical readings have units or measurement classes."""
    from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
    from homeassistant.const import LIGHT_LUX, EntityCategory

    class Reading(_Reading, SensorEntity):
        @property
        def native_value(self):
            return self._value if self.available else None

    class Illuminance(Reading):
        _attr_device_class = SensorDeviceClass.ILLUMINANCE
        _attr_state_class = SensorStateClass.MEASUREMENT
        _attr_native_unit_of_measurement = LIGHT_LUX

    class RawAudio(Reading):
        _attr_entity_category = EntityCategory.DIAGNOSTIC
        _attr_entity_registry_enabled_default = False

    entities = [
        Reading(coordinator, entry_id, "audio_route", "Saída de áudio ativa", "status"),
        Illuminance(coordinator, entry_id, "lux", "Iluminância ambiente", "status"),
        Reading(coordinator, entry_id, "light_status", "Estado do sensor de luz", "status"),
    ]
    entities.extend(
        Reading(coordinator, entry_id, port.lower(), f"Estado da {port}", "status")
        for port in _PORTS
    )
    entities.extend(
        RawAudio(coordinator, entry_id, key, f"{label} (código bruto)", "diagnostic")
        for key, label in _RAW_AUDIO.items()
    )
    return entities


def switches(coordinator, entry_id):
    """Create only authorized switches. Never optimistically cache their state."""
    if not coordinator.writes_enabled:
        return []
    from homeassistant.components.switch import SwitchEntity

    class Toggle(_Control, SwitchEntity):
        @property
        def is_on(self):
            if self.key == "auto_light":
                return self.coordinator.auto_light
            if self.key == "blue_light":
                code = self.coordinator.data["values"].get("blue_light_filter")
                return bool(code) if code in (0, 1) else None
            return self._value

        async def async_turn_on(self, **kwargs):
            await self._write(True)

        async def async_turn_off(self, **kwargs):
            await self._write(False)

    labels = {
        **_POWER_FLAGS,
        "auto_light": "Brilho automático por luz ambiente (SDR)",
        "blue_light": "Filtro de luz azul",
    }
    return [Toggle(coordinator, entry_id, key, name, "switch") for key, name in labels.items()]


def selects(coordinator, entry_id):
    """Offer only supported routes, physical ports and documented picture modes."""
    if not coordinator.writes_enabled:
        return []
    from homeassistant.components.select import SelectEntity
    from homeassistant.exceptions import HomeAssistantError

    class Choice(_Control, SelectEntity):
        @property
        def _choices(self):
            if self.key == "picture_mode":
                return mode_options(self.coordinator.data["values"].get("picture_mode"))
            if self.key == "hdmi":
                ports = self.coordinator.data.get("extras", {}).get("selectable_ports") or ()
                return {port: port for port in _PORTS if port in ports}
            return AUDIO_ROUTES

        @property
        def options(self):
            return list(self._choices.values())

        @property
        def available(self):
            return super().available and len(self._choices) >= (2 if self.key == "picture_mode" else 1)

        @property
        def current_option(self):
            if self.key == "hdmi":
                observation = self.coordinator.observation
                return self._choices.get(observation.input.source) if observation else None
            if self.key == "picture_mode":
                return self._choices.get(self.coordinator.data["values"].get("picture_mode"))
            return self._choices.get(self._value)

        async def async_select_option(self, option):
            for value, label in self._choices.items():
                if option == label:
                    await self._write(value)
                    return
            raise HomeAssistantError("Opção indisponível para a TV.")

    return [
        Choice(coordinator, entry_id, "audio_route", "Saída de áudio", "select"),
        Choice(coordinator, entry_id, "hdmi", "Entrada HDMI", "select"),
        Choice(coordinator, entry_id, "picture_mode", "Modo de imagem (experimental)", "select"),
    ]
