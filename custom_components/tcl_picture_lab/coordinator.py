"""Serialize HTTP updates and preserve context-specific preset storage."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging

from homeassistant.exceptions import HomeAssistantError, ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .ambient import AmbientBacklight
from .bridge import BridgeError, AuthError
from .const import DOMAIN
from .context import SOURCES, ContextError, Preset, PresetController
from .preset_store import PresetCollection
from .protocol import SETTINGS, DisplayError
from .sleep_timer import SleepTimer
from .source_probe import PictureObservation, SourceObservation, normalize_signal

_ROUTES = {"tv": "Alto-falantes da TV", "arc": "ARC/eARC"}
_CEC = {"wake_on_play", "standby_on_sleep"}
_LOGGER = logging.getLogger(__name__)


class PictureCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, client, entry):
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=30), config_entry=entry)
        self.client = client
        self.writes_enabled = entry.data.get("allow_writes") is True
        self.signal_sensor = entry.data.get("signal_sensor")
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, manufacturer="TCL", name="TCL Picture Lab"
        )
        self.operation_lock = asyncio.Lock()
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.presets")
        self.presets = PresetCollection()
        self.last_preset_result = None
        self.auto_light = False
        self.ambient = AmbientBacklight()

    async def async_load_presets(self):
        data = await self.store.async_load()
        if data is not None:
            self.presets = PresetCollection.from_data(data)


    @property
    def panel_active(self):
        return bool(self.last_update_success and self.data and self.data["screen_confirmed_on"])

    @property
    def observation(self):
        return self.data.get("observation") if self.data else None

    @property
    def direct_available(self):
        return bool(self.writes_enabled and self.panel_active and self.data["extras"]["can_picture"]
                    and self.observation.current_identified)

    @property
    def sleep_available(self):
        return bool(self.writes_enabled and self.panel_active and self.data["sleep_timer"])

    @property
    def preset_names(self):
        observation = self.observation
        if observation is None or not observation.video_context.known:
            return ()
        return self.presets.names(observation.video_context)


    def _signal(self, source, raw):
        state = self.hass.states.get(self.signal_sensor) if self.signal_sensor else None
        if state is None or state.attributes.get("source") not in (None, source, raw):
            return "unknown"
        if datetime.now(timezone.utc) - getattr(state, "last_reported", state.last_updated) > timedelta(seconds=90):
            return "unknown"
        return normalize_signal(state.state)

    def _decode(self, frame):
        source = frame.get("input") or "unknown"
        if not isinstance(source, str) or source not in SOURCES:
            raise BridgeError("Entrada inválida no painel.")
        raw = frame.get("raw_input")
        values = {}
        for key, spec in SETTINGS.items():
            value = frame.get("mode" if key == "picture_mode" else key)
            if type(value) is int and spec.minimum <= value <= spec.maximum:
                values[key] = value
        obs = PictureObservation(SourceObservation(raw, source, self._signal(source, raw), frame.get("app") if source == "apps" else None),
                                 values.get("picture_mode"))
        timer = None
        limits = [frame.get(k) for k in ("sleep_timeout", "sleep_minimum", "sleep_maximum")]
        if all(type(v) is int for v in limits) and 0 <= limits[1] <= limits[0] <= limits[2] <= 43200:
            timer = SleepTimer(0, *limits)
        return {"values": values, "observation": obs, "screen_confirmed_on": frame["screen_on"],
                "status": "panel_not_confirmed" if not frame["screen_on"] else
                          "ok" if obs.current_identified else "context_unverified",
                "sleep_timer": timer, "firmware": frame["firmware"], "wifi_port": frame.get("wifi_port"),
                "extras": {**frame, "audio_route": _ROUTES.get(frame.get("audio"))}}

    async def _read_all(self):
        try:
            return self._decode(await self.client.state())
        except AuthError as exc:
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except BridgeError as exc:
            raise UpdateFailed(str(exc)) from exc

    async def _async_update_data(self):
        async with self.operation_lock:
            snapshot = await self._read_all()
            obs = snapshot["observation"]
            if not snapshot["screen_confirmed_on"] or not snapshot["extras"]["can_picture"]:
                self.auto_light = False
            level = self.ambient.target(obs.video_context, snapshot["extras"], snapshot["values"].get("backlight"),
                                        enabled=self.auto_light and self.writes_enabled)
            if level is not None:
                try:
                    snapshot = await self._send(snapshot, "temporary_backlight", level)
                except (HomeAssistantError, ContextError):
                    self.auto_light = False
                    raise UpdateFailed("Brilho automático interrompido.") from None
            return snapshot

    def selection_method(self, key):
        return "http" if key in ("picture_mode", "audio_route") else None

    def extra_available(self, key):
        if key == "auto_light" and self.auto_light:
            return True
        if not self.writes_enabled or not self.panel_active:
            return False
        ex = self.data["extras"]
        if key == "audio_route":
            return ex["can_audio"] and ex["audio_route"] is not None
        if key == "hdmi":
            return bool(ex.get("selectable_ports"))
        if key in _CEC:
            return ex.get("cec_enabled") is True and type(ex.get(key)) is bool
        if not self.direct_available:
            return False
        if key == "picture_mode":
            return ex["can_mode"]
        if key == "blue_light":
            return type(ex.get(key)) is bool
        if key == "auto_light":
            return (ex.get("light_status") == "ok" and self.observation.video_context.known
                    and self.observation.input.signal == "sdr")
        return key == "temporary_backlight" and "backlight" in self.data["values"]

    async def _send(self, snapshot, key, value):
        if not self.writes_enabled or not snapshot["screen_confirmed_on"]:
            raise HomeAssistantError("Ajustes bloqueados.")
        expected = {}
        obs = snapshot["observation"]
        if key not in _CEC | {"audio", "hdmi", "sleep_timeout"}:
            if (not snapshot["extras"]["can_picture"] or not obs.current_identified
                    or self._signal(obs.input.source, obs.input.raw_input) != obs.input.signal):
                raise ContextError("A entrada ou o sinal mudou.")
            expected = dict(input=obs.input.source, raw_input=obs.input.raw_input, mode=obs.picture_mode)
            if key in ("temporary_backlight", "backlight"):
                expected["previous"] = snapshot["values"]["backlight"]
        try:
            reply = await self.client.adjust(key, value, **expected)
            if "sleep_timeout" not in reply:
                if key == "mode" or reply.get("raw_input") != obs.input.raw_input or reply.get("mode") != obs.picture_mode:
                    return await self._read_all()
                reply = {**snapshot["extras"], **reply}
            return self._decode(reply)
        except AuthError as exc:
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except BridgeError as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def _change(self, key, value):
        try:
            self.async_set_updated_data(await self._send(self.data, key, value))
        except ConfigEntryAuthFailed:
            raise
        except (ContextError, UpdateFailed, HomeAssistantError) as exc:
            self.async_set_update_error(exc)
            raise HomeAssistantError(str(exc)) from exc

    async def async_run_extra(self, key, value=None):
        async with self.operation_lock:
            if not self.extra_available(key):
                raise HomeAssistantError("Controle indisponível.")
            if key in _CEC | {"auto_light", "blue_light"} and type(value) is not bool:
                raise HomeAssistantError("Esperado ligar ou desligar.")
            if key == "hdmi" and value not in self.data["extras"].get("selectable_ports", []):
                raise HomeAssistantError("Entrada indisponível.")
            if key == "audio_route" and value not in _ROUTES.values():
                raise HomeAssistantError("Saída inválida.")
            if key == "picture_mode" and (type(value) is not int or value not in (46, 47, 51)):
                raise HomeAssistantError("Modo incompatível.")
            if key == "temporary_backlight" and (type(value) is not int or not 0 <= value <= 100):
                raise HomeAssistantError("Nível de iluminação inválido.")
            if key == "auto_light":
                self.ambient.reset()
                self.auto_light = value is True
                self.async_update_listeners()
                return
            if key == "audio_route":
                key, value = "audio", {v: k for k, v in _ROUTES.items()}.get(value)
            elif key == "picture_mode":
                key = "mode"
            await self._change(key, value)

    async def async_set_sleep_timeout(self, seconds):
        async with self.operation_lock:
            if not self.sleep_available:
                raise HomeAssistantError("Repouso indisponível.")
            timer = self.data["sleep_timer"]
            if type(seconds) is not int or not timer.minimum <= seconds <= timer.maximum:
                raise HomeAssistantError("Tempo inválido.")
            await self._change("sleep_timeout", seconds)

    @staticmethod
    def validate_setting(setting, value):
        spec = SETTINGS.get(setting)
        if not spec or not spec.writable or type(value) is not int or not spec.minimum <= value <= spec.maximum:
            raise DisplayError("Ajuste ou valor inválido.")

    async def async_set_picture_value(self, setting, value):
        async with self.operation_lock:
            if not self.direct_available or setting not in self.data["values"]:
                raise HomeAssistantError("Ajuste indisponível.")
            try:
                self.validate_setting(setting, value)
            except DisplayError as exc:
                raise HomeAssistantError(str(exc)) from exc
            await self._change(setting, value)

    async def _observe(self):
        snapshot = await self._read_all()
        if not snapshot["screen_confirmed_on"] or not snapshot["extras"]["can_picture"]:
            raise ContextError("Contexto não confirmado.")
        return snapshot["observation"]

    async def _read(self, setting):
        return (await self._read_all())["values"][setting]

    def _preset_controller(self, expected):
        async def get_context():
            return (await self._observe()).video_context

        async def write(setting, value):
            snapshot = await self._read_all()
            if snapshot["observation"] != expected:
                raise ContextError("A entrada ou modo mudou.")
            result = await self._send(snapshot, setting, value)
            return result["values"][setting]

        return PresetController(get_context, self._read, write, self.validate_setting)

    async def async_save_preset(self, name, replace=False, selected_settings=None):
        async with self.operation_lock:
            try:
                expected = await self._observe()
                snapshot = await self._read_all()
                if snapshot["observation"] != expected:
                    raise ContextError("O contexto mudou durante a captura.")
                settings = [key for key, spec in SETTINGS.items()
                            if spec.writable and key in snapshot["values"]]
                if selected_settings:
                    if any(key not in settings for key in selected_settings):
                        raise ContextError("Há ajustes solicitados indisponíveis neste contexto.")
                    settings = selected_settings
                preset = await self._preset_controller(expected).capture(name, settings)
                candidate = PresetCollection.from_data(self.presets.to_data())
                candidate.put(preset, replace=replace)
                await self.store.async_save(candidate.to_data())
                self.presets = candidate
            except (DisplayError, ContextError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    async def async_remove_preset(self, name, expected_context):
        async with self.operation_lock:
            try:
                candidate = PresetCollection.from_data(self.presets.to_data())
                candidate.remove(name, expected_context)
                await self.store.async_save(candidate.to_data())
                self.presets = candidate
            except (DisplayError, ContextError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    async def async_define_preset(self, name, context, values, replace=False):
        async with self.operation_lock:
            try:
                for setting, value in values.items():
                    self.validate_setting(setting, value)
                preset = Preset(name, context, values)
                candidate = PresetCollection.from_data(self.presets.to_data())
                candidate.put(preset, replace=replace)
                await self.store.async_save(candidate.to_data())
                self.presets = candidate
            except (DisplayError, ContextError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    async def _apply_preset(self, preset, expected):
        if not self.writes_enabled:
            raise HomeAssistantError("Os ajustes estão bloqueados nesta configuração.")
        result = await self._preset_controller(expected).apply(preset)
        self.last_preset_result = {
            "status": result.status, "applied": list(result.applied), "unchanged": list(result.unchanged),
            "failed_setting": result.failed_setting, "uncertain_setting": result.uncertain_setting,
            "detail": result.detail,
        }
        if not result.successful:
            raise HomeAssistantError(result.detail or result.status)

    async def async_apply_preset(self, name, expected_context=None):
        async with self.operation_lock:
            try:
                expected = await self._observe()
                if self.observation is None or expected != self.observation:
                    raise ContextError("O contexto mudou desde a leitura. Selecione novamente o perfil.")
                if expected_context is not None and expected.video_context != expected_context:
                    raise ContextError("O contexto ativo não corresponde ao solicitado.")
                preset = self.presets.get(name, expected.video_context)
                await self._apply_preset(preset, expected)
            except (DisplayError, ContextError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    async def async_apply_ambient(self, context, level, min_change):
        async with self.operation_lock:
            try:
                expected = await self._observe()
                if expected.video_context != context:
                    raise ContextError("A entrada, o sinal ou modo de imagem não corresponde à automação.")
                if abs(await self._read("backlight") - level) < min_change:
                    return
                await self._apply_preset(Preset("ambient", context, {"backlight": level}), expected)
            except (DisplayError, ContextError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())
