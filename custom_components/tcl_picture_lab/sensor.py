"""Read-only display values and firmware verification state."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import audio
from .connection import connection_details
from .const import LABELS
from .extra_entities import sensors
from .protocol import SETTINGS

_EXPERIMENTAL = ("picture_mode", "blue_light_filter", "auto_light", "audio_route")


def _unavailable_reasons(coordinator, preset_names):
    """Explain the current entity gates without exposing raw data or taking action."""
    data = coordinator.data
    observation = coordinator.observation
    extras = data.get("extras", {})
    common = None
    if not coordinator.writes_enabled:
        common = "Ajustes desativados nas opções da integração."
    elif data.get("screen_confirmed_on") is False:
        common = "A TV não confirmou que a tela está ligada."
    elif not coordinator.adb_active:
        common = "Entidade ADB indisponível."
    elif data.get("fingerprint") != coordinator.controller.profile.jar_sha256:
        common = "Firmware da TV sem confirmação."
    elif not observation or "picture_mode" not in data["values"]:
        common = "Modo de imagem sem confirmação."
    elif data.get("adb_entity_id") != coordinator.resolve_entity_id():
        common = "Vínculo ADB alterado. Aguarde uma nova leitura."

    picture = common
    if not picture and not observation.current_identified:
        picture = "Entrada ou aplicativo atual sem identificação."

    reasons = {}
    if not (preset_names and coordinator.direct_available):
        if picture:
            reason = picture
        elif not observation.video_context.known:
            reason = "Formato do sinal de vídeo sem confirmação."
        else:
            reason = "Nenhum perfil salvo para a combinação atual de entrada, sinal e modo."
        reasons["Perfil da entrada atual"] = reason

    if not coordinator.extra_available("auto_light"):
        blockers = []
        if picture:
            blockers.append(picture)
        else:
            if observation.input.signal != "sdr":
                blockers.append("É preciso confirmar um sinal SDR.")
            if "backlight" not in data["values"]:
                blockers.append("Iluminação do painel sem leitura.")
            status = extras.get("light_status")
            if status != "ok":
                blockers.append({
                    "saturated": "Sensor de luz saturado.",
                    "stale": "Leitura de luz desatualizada.",
                }.get(status, "Sensor de luz indisponível."))
        reasons["Brilho automático por luz ambiente (SDR)"] = " ".join(blockers)

    no_method = "Sem comando direto validado para esta versão de software ou modo da TV."
    if not coordinator.extra_available("audio_route"):
        reasons["Saída de áudio"] = common or (
            no_method if extras.get("audio_route") in (audio.TV, audio.ARC)
            else "A TV não confirmou uma saída única nos alto-falantes ou em ARC/eARC."
        )
    if not coordinator.extra_available("picture_mode"):
        reasons["Modo de imagem (experimental)"] = picture or (
            "O modo de imagem exige uma entrada HDMI confirmada."
            if observation.input.source not in ("HDMI1", "HDMI2", "HDMI3", "HDMI4")
            else "A HDMI não está em primeiro plano na tela da TV."
            if extras.get("hdmi_in_focus") is not True
            else no_method if not coordinator.selection_method("picture_mode")
            else "O modo atual não tem opções de troca reconhecidas."
        )
    return reasons


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = [PictureStatus(coordinator, entry.entry_id)]
    entities.extend((
        ConnectionSensor(coordinator, entry, "tv_ip", "IP da TV", "mdi:ip-network"),
        ConnectionSensor(coordinator, entry, "debug_port", "Porta de depuração Wi-Fi", "mdi:ethernet"),
    ))
    entities.extend(ContextSensor(coordinator, entry.entry_id, key, label)
                    for key, label in (("source", "Entrada ativa"), ("signal", "Sinal ativo"), ("app", "Aplicativo ativo")))
    entities.extend(
        PictureSensor(coordinator, entry.entry_id, key)
        for key, setting in SETTINGS.items()
        if not setting.writable or not coordinator.writes_enabled
    )
    entities.extend(sensors(coordinator, entry.entry_id))
    async_add_entities(entities)


class ConnectionSensor(CoordinatorEntity, SensorEntity):
    """Show the source of each value, including configured values during sleep."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, key, name, icon):
        super().__init__(coordinator)
        self._entry = entry
        self.key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = coordinator.device_info

    @property
    def _reading(self):
        return connection_details(self.coordinator, self._entry).get(self.key, (None, None))

    @property
    def available(self):
        return super().available and self._reading[0] is not None

    @property
    def native_value(self):
        return self._reading[0]

    @property
    def extra_state_attributes(self):
        return {"origem": self._reading[1]} if self.available else {}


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
        preset_names = list(self.coordinator.preset_names)
        return {
            "adb_entity_id": self.coordinator.data["adb_entity_id"],
            "adb_entity_state": self.coordinator.data["adb_entity_state"],
            "screen_confirmed_on": self.coordinator.data["screen_confirmed_on"],
            "display_jar_sha256": self.coordinator.data["fingerprint"],
            "extra_error": self.coordinator.data.get("extra_error"),
            "light_status": self.coordinator.data.get("extras", {}).get("light_status"),
            "writes_enabled": self.coordinator.writes_enabled,
            "raw_input": observation.input.raw_input if observation else None,
            "context_verified": bool(observation and observation.video_context.known),
            "confirmed_readings": list(self.coordinator.data["values"]),
            "documented_writes": [key for key, spec in self.coordinator.controller.profile.settings.items() if spec.writable],
            "experimental_controls": list(_EXPERIMENTAL),
            "unverified_controls": [
                *_EXPERIMENTAL, "contrast", "dynamic_contrast", "color_space",
                "hdmi", "wake_on_play", "standby_on_sleep",
            ],
            "unsupported_controls": [
                "black_level", "hue", "saturation", "sharpness", "color_temperature",
                "hdr", "local_dimming", "motion", "native_adaptive_brightness",
            ],
            "matching_presets": preset_names,
            "metodos_selecao": {
                name: self.coordinator.selection_method(key)
                for name, key in (("Saída de áudio", "audio_route"), ("Modo de imagem", "picture_mode"))
                if self.coordinator.extra_available(key)
            },
            "motivos_indisponibilidade": _unavailable_reasons(self.coordinator, preset_names),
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
