"""Poll current picture settings and protect every operation against context changes."""

import asyncio
from datetime import timedelta
import logging

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import audio, direct_audio, direct_picture, hdmi, picture_extras
from .ambient import AmbientBacklight
from .connection import add_offline_diagnostics
from .const import CONF_ADB_ENTRY_ID, DOMAIN
from .context import ContextError, Preset, PresetController
from .features import AUDIO_REFRESH, EXTRA_COMMAND, confirmed_audio_extras, parse_extras
from .preset_store import PresetCollection
from .protocol import DisplayError
from .sleep_timer import TimerError, read_timer, set_timer
from .source_probe import PictureObservation
from .transport import TransportError

LOGGER = logging.getLogger(__name__)
_CEC = {"wake_on_play", "standby_on_sleep"}
_EXTRA_ERRORS = (DisplayError, TransportError, ContextError, ValueError)


class PictureCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, controller, writes_enabled, resolve_entity_id, entry, source_probe):
        super().__init__(hass, LOGGER, name=DOMAIN, update_interval=timedelta(seconds=60), config_entry=entry)
        self.controller = controller
        self.writes_enabled = writes_enabled
        self.adb_entry_id = getattr(entry, "data", {}).get(CONF_ADB_ENTRY_ID)
        self.resolve_entity_id = resolve_entity_id
        self.probe = source_probe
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
        if self.state_is_active(state) or state.state == "off":
            result["screen_confirmed_on"] = await self.probe.screen_on()
            if result["screen_confirmed_on"]:
                return True
            if state.state != "off":
                result["status"] = "panel_not_confirmed"
                return False
        result["status"] = f"adb_{state.state}"
        return False

    async def _confirm_awake(self):
        """An HDMI session can change to 'off' inside the operation lock."""
        awake = await self.probe.screen_on()
        if not self.data or self.data["adb_entity_id"] != self.resolve_entity_id():
            return False
        state = self.adb_state
        if state is None or not (self.state_is_active(state) or state.state == "off"):
            return False
        if state.state == "off" or not awake:
            self.data = {**self.data, "adb_entity_state": state.state, "screen_confirmed_on": awake}
            self.async_update_listeners()
        return awake

    async def _read_all(self):
        entity_id = self.resolve_entity_id()
        state = self.hass.states.get(entity_id) if entity_id else None
        result = {
            "status": "adb_unavailable", "values": {}, "fingerprint": None, "observation": None,
            "firmware": None,
            "adb_entity_id": entity_id, "adb_entity_state": state.state if state else None,
            "screen_confirmed_on": None,
            "sleep_timer": None,
            "extras": {}, "extra_error": None,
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
            firmware, values = await self.controller.read_snapshot()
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
            extras = {}
            if "picture_mode" in values:
                try:
                    extras = parse_extras(await self.controller.shell(EXTRA_COMMAND), self.probe.input_map)
                except (TransportError, ValueError):
                    result["extra_error"] = "extra_read_failed"
            current = self.hass.states.get(entity_id)
            if self.resolve_entity_id() != entity_id or not current:
                raise ContextError("O vínculo ADB mudou durante a leitura.")
            if not await self._check_power(result, current):
                return result
            result["observation"] = PictureObservation(source_after, values.get("picture_mode"))
            result["firmware"] = firmware
            result["values"] = values
            result["sleep_timer"] = timer
            result["extras"] = extras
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
            snapshot = await self._read_all()
            await add_offline_diagnostics(self, self.adb_entry_id, snapshot)
            if self.auto_light and snapshot["status"] == "panel_not_confirmed":
                self.auto_light = False
                snapshot["extra_error"] = "auto_light_stopped"
            expected = snapshot["observation"]
            current = snapshot["values"].get("backlight")
            level = self.ambient.target(
                expected.video_context if expected and expected.current_identified else None,
                snapshot["extras"], current, enabled=self.auto_light and self.writes_enabled,
            )
            if level is not None:
                try:
                    if (snapshot["adb_entity_id"] != self.resolve_entity_id()
                            or not await self.probe.screen_on()
                            or await self.controller.read("backlight") != current):
                        raise ContextError("O brilho ou o contexto mudou.")
                    snapshot["values"]["backlight"] = await picture_extras.set_temporary_backlight(
                        self.controller.shell, self.probe, expected, level
                    )
                except _EXTRA_ERRORS:
                    self.auto_light = False
                    snapshot = await self._read_all()
                    snapshot["extra_error"] = "auto_light_stopped"
            return snapshot

    def selection_method(self, key):
        """Choose before starting. A failed direct write must never open a menu."""
        if key not in ("audio_route", "picture_mode") or not self.data:
            return None
        firmware = self.data.get("firmware")
        if (key == "audio_route" and direct_audio.supported(firmware, self.data["extras"])
                or key == "picture_mode" and direct_picture.supported(firmware, self.observation)):
            return "direct"
        return None

    def extra_available(self, key):
        """Gate controls on verified readings for this specific ADB binding."""
        if key == "auto_light" and self.auto_light:
            return True  # Disarming is local and must work even after a disconnect.
        if not (self.writes_enabled and self.adb_active and self.data
                and self.data["adb_entity_id"] == self.resolve_entity_id()
                and self.data["fingerprint"] == self.controller.profile.jar_sha256
                and self.observation and "picture_mode" in self.data["values"]):
            return False
        extras = self.data["extras"]
        values = self.data["values"]
        if key in ("audio_route", "picture_mode") and not self.selection_method(key):
            return False
        if key == "audio_route":
            return extras.get(key) in (audio.TV, audio.ARC)
        if key == "hdmi":
            return bool(extras.get("selectable_ports"))
        if key in _CEC:
            return extras.get("cec_enabled") is True and type(extras.get(key)) is bool
        if not self.observation.current_identified:
            return False
        if key == "picture_mode":
            return (extras.get("hdmi_in_focus") is True
                    and self.observation.input.source in ("HDMI1", "HDMI2", "HDMI3", "HDMI4")
                    and bool(picture_extras.mode_options(values["picture_mode"])))
        if key == "blue_light":
            return values.get("blue_light_filter") in (0, 1)
        if key == "auto_light":
            return ("backlight" in values and extras.get("light_status") == "ok"
                    and self.observation.video_context.known and self.observation.input.signal == "sdr")
        return key == "temporary_backlight" and "backlight" in values

    async def async_run_extra(self, key, value=None):
        """Serialize TV commands with polling, direct settings and presets."""
        async with self.operation_lock:
            if key == "auto_light" and value is False:
                self.auto_light = False
                self.ambient.reset()
                self.async_update_listeners()
                return
            if not self.writes_enabled or not self.extra_available(key):
                raise HomeAssistantError("Recurso indisponível para o estado atual da TV.")
            shell = self.controller.shell
            expected = self.observation
            refresh_all = key != "auto_light"
            try:
                firmware = await self.controller.verify_firmware()
                if firmware != self.data.get("firmware"):
                    raise ContextError("O firmware mudou desde a leitura. Confira os controles disponíveis.")
                if not await self._confirm_awake() or not self.extra_available(key):
                    raise ContextError("Tela desligada ou vínculo ADB alterado.")
                if key == "auto_light":
                    if value is not True or await self._observe() != expected:
                        raise ContextError("O contexto do brilho automático mudou.")
                    self.ambient.reset()
                    self.auto_light = True
                    self.async_update_listeners()
                    return
                if key == "audio_route":
                    await direct_audio.select_output(shell, value, self._confirm_awake)
                    extras = confirmed_audio_extras(
                        await shell(AUDIO_REFRESH), self.probe.input_map, expected
                    )
                    if (not self.adb_active or self.resolve_entity_id() != self.data["adb_entity_id"]
                            or extras.get("audio_route") != value
                            or not direct_audio.supported(firmware, extras)):
                        raise ContextError("A saída de áudio ou o vínculo ADB mudou após o ajuste.")
                    self.ambient.reset()
                    self.async_set_updated_data({
                        **self.data, "adb_entity_state": self.adb_state.state,
                        "extras": extras, "extra_error": None, "screen_confirmed_on": True,
                    })
                    refresh_all = False
                elif key == "hdmi":
                    await hdmi.select_hdmi(shell, self.probe, value)
                elif key in _CEC:
                    await hdmi.set_cec(shell, key, value)
                elif key == "picture_mode":
                    await direct_picture.set_mode(shell, self.probe, expected, value)
                elif key == "blue_light":
                    await picture_extras.set_filter(shell, self.probe, expected, value)
                elif key == "temporary_backlight":
                    await picture_extras.set_temporary_backlight(shell, self.probe, expected, value)
                else:
                    raise ContextError("Comando não reconhecido.")
            except _EXTRA_ERRORS as error:
                raise HomeAssistantError(str(error)) from error
            finally:
                if refresh_all:
                    self.ambient.reset()
                    self.async_set_updated_data(await self._read_all())

    async def async_set_sleep_timeout(self, seconds):
        """Set the active Android user's idle timeout independently of video presets."""
        async with self.operation_lock:
            if not self.sleep_available:
                raise HomeAssistantError("Tempo de repouso indisponível.")
            expected = self.data["sleep_timer"]
            try:
                expected.validate(seconds)
                await self.controller.verify_firmware()
                if not await self._confirm_awake() or not self.sleep_available:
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
            if not self.adb_active or await self.probe.observe_source() != expected.input:
                raise ContextError("A entrada, o sinal ou a disponibilidade mudou antes do ajuste.")
            # The player can go off while the source dump is in flight. An
            # earlier panel snapshot must never authorize this final write.
            if not self.adb_active or not await self._confirm_awake():
                raise ContextError("A TV não confirmou que a tela está ligada antes do ajuste.")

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
