"""Poll current picture settings and protect every operation against context changes."""

import asyncio
from datetime import timedelta
import logging

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .context import ContextError, Preset, PresetController
from .preset_store import PresetCollection
from .protocol import DisplayError
from .sleep_timer import TimerError, read_timer, set_timer
from .source_probe import PictureObservation
from .transport import TransportError

LOGGER = logging.getLogger(__name__)


class PictureCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, controller, writes_enabled, resolve_entity_id, entry, source_probe):
        super().__init__(hass, LOGGER, name=DOMAIN, update_interval=timedelta(seconds=60), config_entry=entry)
        self.controller = controller
        self.writes_enabled = writes_enabled
        self.resolve_entity_id = resolve_entity_id
        self.probe = source_probe
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, manufacturer="TCL", name="TCL Picture Lab"
        )
        self.operation_lock = asyncio.Lock()
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.presets")
        self.presets = PresetCollection()
        self.last_preset_result = None

    async def async_load_presets(self):
        data = await self.store.async_load()
        if data is not None:
            self.presets = PresetCollection.from_data(data)

    @staticmethod
    def state_is_active(state):
        return state is not None and state.state not in ("off", "standby", "unavailable", "unknown")

    @property
    def adb_state(self):
        entity_id = self.resolve_entity_id()
        return self.hass.states.get(entity_id) if entity_id else None

    @property
    def adb_active(self):
        state = self.adb_state
        if self.state_is_active(state):
            return True
        return bool(
            state and state.state == "off" and self.data
            and self.data["adb_entity_id"] == self.resolve_entity_id()
            and self.data["screen_confirmed_on"]
        )

    @property
    def observation(self):
        return self.data.get("observation") if self.data else None

    @property
    def direct_available(self):
        return bool(
            self.writes_enabled and self.adb_active
            and self.observation and self.observation.current_identified
        )

    @property
    def sleep_available(self):
        return bool(
            self.writes_enabled and self.adb_active and self.data
            and self.data["sleep_timer"] and self.data["adb_entity_id"] == self.resolve_entity_id()
        )

    @property
    def preset_names(self):
        observation = self.observation
        if observation is None or not observation.video_context.known:
            return ()
        return self.presets.names(observation.video_context)

    async def _observe(self):
        if not self.adb_active:
            raise ContextError("A entidade ADB está indisponível ou desligada.")
        if self.adb_state.state == "off" and not await self.probe.screen_on():
            raise ContextError("A TV não confirmou que a tela está ligada.")
        return await self.probe.observe(lambda: self.controller.read("picture_mode"))

    async def _check_power(self, result, state):
        """Distinguish a sleeping panel from an idle Android media session."""
        if self.state_is_active(state):
            return True
        if state.state == "off":
            result["screen_confirmed_on"] = await self.probe.screen_on()
            if result["screen_confirmed_on"]:
                return True
        result["status"] = f"adb_{state.state}"
        return False

    async def _read_all(self):
        entity_id = self.resolve_entity_id()
        state = self.hass.states.get(entity_id) if entity_id else None
        result = {
            "status": "adb_unavailable", "values": {}, "fingerprint": None, "observation": None,
            "adb_entity_id": entity_id, "adb_entity_state": state.state if state else None,
            "screen_confirmed_on": None,
            "sleep_timer": None,
        }
        if entity_id is None:
            result["status"] = "adb_entity_not_linked"
            return result
        if state is None:
            result["status"] = "adb_state_missing"
            return result
        try:
            if not await self._check_power(result, state):
                return result
            result["fingerprint"] = await self.controller.identify()
            source_before = await self.probe.observe_source()
            result["observation"] = PictureObservation(source_before, None)
            values = await self.controller.read_all()
            source_after = await self.probe.observe_source()
            if source_before != source_after:
                raise ContextError("A entrada ou o sinal mudou durante a leitura dos ajustes.")
            timer = None
            if self.writes_enabled and "picture_mode" in values:
                try:
                    timer = await read_timer(self.controller.shell)
                except (TimerError, TransportError):
                    # An unsupported Android power policy does not invalidate picture data.
                    pass
            current = self.hass.states.get(entity_id)
            if self.resolve_entity_id() != entity_id or not current:
                raise ContextError("O vínculo ADB mudou durante a leitura.")
            if not await self._check_power(result, current):
                return result
            result["observation"] = PictureObservation(source_after, values.get("picture_mode"))
            result["values"] = values
            result["sleep_timer"] = timer
        except (DisplayError, TransportError, ContextError) as error:
            result["status"] = str(error)
            return result
        if len(values) == len(self.controller.profile.settings):
            result["status"] = "verified" if result["observation"].video_context.known else "context_incomplete"
        else:
            result["status"] = "partial_readings" if values else "no_verified_readings"
        return result

    async def _async_update_data(self):
        async with self.operation_lock:
            return await self._read_all()

    async def async_set_sleep_timeout(self, seconds):
        """Set the active Android user's idle timeout independently of video presets."""
        async with self.operation_lock:
            if not self.sleep_available:
                raise HomeAssistantError("Tempo de repouso indisponível.")
            expected = self.data["sleep_timer"]
            try:
                expected.validate(seconds)
                await self.controller.verify_firmware()
                if not await self.probe.screen_on() or not self.sleep_available:
                    raise TimerError("Tela desligada ou vínculo ADB alterado.")
                updated = await set_timer(self.controller.shell, expected, seconds)
            except (DisplayError, TimerError, TransportError) as error:
                self.data = {**self.data, "sleep_timer": None}
                self.async_update_listeners()
                raise HomeAssistantError(str(error)) from error
            self.data = {**self.data, "sleep_timer": updated}
            self.async_update_listeners()

    async def _guarded_write(self, expected, setting, value):
        if not self.writes_enabled or not expected.current_identified:
            raise ContextError("Ajustes bloqueados ou entrada atual não identificada.")

        async def guard():
            if not self.adb_active or not await self.probe.screen_on():
                raise ContextError("A TV não confirmou que a tela está ligada antes do ajuste.")
            if await self.probe.observe_source() != expected.input or not self.adb_active:
                raise ContextError("A entrada, o sinal ou a disponibilidade mudou antes do ajuste.")

        actual = await self.controller.set(
            setting, value, expected_picture_mode=expected.picture_mode, guard=guard
        )
        if await self._observe() != expected:
            raise ContextError("Contexto mudou após o envio; o ajuste pode ter sido aplicado.")
        return actual

    async def async_set_picture_value(self, setting, value):
        async with self.operation_lock:
            try:
                expected = self.observation
                if not self.direct_available or setting not in self.data["values"]:
                    raise ContextError("Ajuste indisponível para a entrada atual.")
                if await self._observe() != expected:
                    raise ContextError("Contexto mudou desde a leitura. Confirme a entrada e tente novamente.")
                await self._guarded_write(expected, setting, value)
            except (DisplayError, TransportError, ContextError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    def _preset_controller(self, expected):
        async def get_context():
            return (await self._observe()).video_context

        async def write(setting, value):
            return await self._guarded_write(expected, setting, value)

        return PresetController(get_context, self.controller.read, write, self.controller.validate_setting)

    async def async_save_preset(self, name, replace=False, selected_settings=None):
        async with self.operation_lock:
            try:
                expected = await self._observe()
                snapshot = await self._read_all()
                if snapshot["observation"] != expected:
                    raise ContextError("O contexto mudou durante a captura.")
                settings = [key for key, spec in self.controller.profile.settings.items()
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
            except (DisplayError, ContextError, TransportError, KeyError, ValueError) as error:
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
            except (DisplayError, ContextError, TransportError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    async def async_define_preset(self, name, context, values, replace=False):
        async with self.operation_lock:
            try:
                for setting, value in values.items():
                    self.controller.validate_setting(setting, value)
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
            except (DisplayError, ContextError, TransportError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())

    async def async_apply_ambient(self, context, level, min_change):
        async with self.operation_lock:
            try:
                expected = await self._observe()
                if expected.video_context != context:
                    raise ContextError("A entrada, o sinal ou modo de imagem não corresponde à automação.")
                if abs(await self.controller.read("backlight") - level) < min_change:
                    return
                await self._apply_preset(Preset("ambient", context, {"backlight": level}), expected)
            except (DisplayError, ContextError, TransportError, KeyError, ValueError) as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                self.async_set_updated_data(await self._read_all())
