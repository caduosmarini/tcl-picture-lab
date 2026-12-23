"""Check the diagnostic against real entity availability using an offline coordinator."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from custom_components.tcl_picture_lab import audio, direct_audio, direct_picture
from custom_components.tcl_picture_lab.context import Preset
from custom_components.tcl_picture_lab.protocol import PictureController
from custom_components.tcl_picture_lab.source_probe import PictureObservation, SourceObservation
from test_adb_recovery import CoordinatorEntityStub
from test_coordinator import HAError, load_coordinator


PROFILE = "Perfil da entrada atual"
LIGHT = "Brilho automático por luz ambiente (SDR)"
ROUTE = "Saída de áudio"


class DiagnosticReasonTests(unittest.TestCase):
    def setUp(self):
        coordinator_class = load_coordinator()
        self.enterContext(patch.dict(sys.modules, {
            "homeassistant.components.sensor": SimpleNamespace(SensorEntity=object),
            "homeassistant.components.select": SimpleNamespace(SelectEntity=object),
            "homeassistant.components.switch": SimpleNamespace(SwitchEntity=object),
            "homeassistant.const": SimpleNamespace(EntityCategory=SimpleNamespace(DIAGNOSTIC="diagnostic")),
            "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=HAError),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(CoordinatorEntity=CoordinatorEntityStub),
        }))
        sensor = importlib.import_module("custom_components.tcl_picture_lab.sensor")
        select = importlib.import_module("custom_components.tcl_picture_lab.select")
        extra = importlib.import_module("custom_components.tcl_picture_lab.extra_entities")
        self.entity_id = "media_player.example"
        self.player = SimpleNamespace(state="off")
        hass = SimpleNamespace(states={self.entity_id: self.player}, storage={})
        self.shell = AsyncMock()
        self.addCleanup(self.shell.assert_not_awaited)
        self.coordinator = coordinator_class(
            hass, PictureController(self.shell), True, lambda: self.entity_id,
            SimpleNamespace(entry_id="example"), None,
        )
        self.data = {
            "adb_entity_id": self.entity_id, "adb_entity_state": "off", "screen_confirmed_on": True,
            "fingerprint": self.coordinator.controller.profile.jar_sha256,
            "values": {"picture_mode": 0, "backlight": 50},
            "extras": {
                "light_status": "ok", "audio_route": audio.TV, "hdmi_in_focus": True,
                "network": {"addresses": ("hidden-address",), "port": 54321},
            },
        }
        self.coordinator.data = self.data
        self.observe()
        self.status = sensor.PictureStatus(self.coordinator, "example")
        self.controls = [
            select.PresetSelect(self.coordinator, "example"),
            next(e for e in extra.switches(self.coordinator, "example") if e.key == "auto_light"),
            *(e for e in extra.selects(self.coordinator, "example") if e.key in ("audio_route", "picture_mode")),
        ]
        self.audio_supported = self.enterContext(patch.object(direct_audio, "supported", return_value=True))
        self.picture_supported = self.enterContext(patch.object(direct_picture, "supported", return_value=True))

    def observe(self, source="HDMI2", signal="sdr"):
        self.data["observation"] = PictureObservation(SourceObservation("HW16", source, signal), 0)

    def reasons(self):
        found = self.status.extra_state_attributes["motivos_indisponibilidade"]
        self.assertEqual(set(found), {e._attr_name for e in self.controls if not e.available})
        self.assertTrue(all(isinstance(reason, str) and reason.strip() for reason in found.values()))
        for private in ("hidden-address", "54321", self.entity_id):
            self.assertNotIn(private, str(found))
        return found

    def test_only_verified_direct_methods(self):
        self.audio_supported.return_value = self.picture_supported.return_value = False
        self.assertEqual(self.status.extra_state_attributes["metodos_selecao"], {})
        self.assertIn("direto", self.reasons()["Saída de áudio"])
        self.assertIn("direto", self.reasons()["Modo de imagem (experimental)"])
        self.audio_supported.return_value = self.picture_supported.return_value = True
        self.assertEqual(self.status.extra_state_attributes["metodos_selecao"],
                         {"Saída de áudio": "direct", "Modo de imagem": "direct"})
        self.assertNotIn("Saída de áudio", self.reasons())
        self.data["extras"]["hdmi_in_focus"] = False
        self.assertIn("primeiro plano", self.reasons()["Modo de imagem (experimental)"])
        self.observe(source="tv")
        self.assertIn("HDMI", self.reasons()["Modo de imagem (experimental)"])
        self.data["extras"]["audio_route"] = None
        self.assertIn("saída única", self.reasons()["Saída de áudio"])

    def test_unknown_signal_saturation_and_arc_are_separate_reasons(self):
        self.observe(signal="unknown")
        self.data["extras"].update(light_status="saturated", audio_route=audio.ARC)
        reasons = self.reasons()
        self.assertIn("sinal de vídeo", reasons[PROFILE])
        self.assertIn("SDR", reasons[LIGHT])
        self.assertIn("saturado", reasons[LIGHT])
        self.assertNotIn(ROUTE, reasons)
        self.assertNotIn("Abrir equalizador", reasons)

    def test_exact_preset_match_clears_reason_even_when_value_differs(self):
        self.assertIn("Nenhum perfil", self.reasons()[PROFILE])
        context = self.coordinator.observation.video_context
        self.coordinator.presets.put(Preset("Noite", context, {"backlight": 20}))
        self.assertEqual(self.reasons(), {})
        self.observe(source="HDMI1")
        self.assertIn("Nenhum perfil", self.reasons()[PROFILE])
        self.observe(source="unknown")
        self.assertIn("Entrada", self.reasons()[PROFILE])
        self.assertNotIn(ROUTE, self.reasons())

    def test_light_status_and_missing_route_do_not_assume_arc_or_hdr(self):
        self.data["extras"].clear()
        self.assertIn("indisponível", self.reasons()[LIGHT])
        self.assertIn("saída única", self.reasons()[ROUTE])
        self.data["extras"]["light_status"] = "stale"
        self.assertIn("desatualizada", self.reasons()[LIGHT])
        self.data["extras"]["light_status"] = "ok"
        del self.data["values"]["backlight"]
        self.assertIn("painel", self.reasons()[LIGHT])
        self.data["values"]["backlight"] = 50
        self.observe(signal="hdr10")
        self.assertIn("SDR", self.reasons()[LIGHT])
        self.assertNotIn("saturado", self.reasons()[LIGHT])

    def test_offline_disarming_remains_available_and_hides_stale_blockers(self):
        self.coordinator.auto_light = True
        self.data["screen_confirmed_on"] = False
        self.data["extras"].update(light_status="saturated", audio_route=audio.ARC)
        reasons = self.reasons()
        self.assertNotIn(LIGHT, reasons)
        self.assertIn("tela", reasons[PROFILE])
        self.assertIn("tela", reasons[ROUTE])
        self.assertNotIn("ARC", reasons[ROUTE])

    def test_global_gates_take_priority_over_old_measurements(self):
        self.coordinator.writes_enabled = False
        self.assertTrue(all("desativados" in value for value in self.reasons().values()))
        self.coordinator.writes_enabled = True
        self.player.state = "unavailable"
        self.assertTrue(all("ADB" in value for value in self.reasons().values()))
        self.player.state = "playing"
        self.data["adb_entity_id"] = "media_player.previous"
        self.assertIn("Vínculo", self.reasons()[ROUTE])
        self.data["adb_entity_id"] = self.entity_id
        self.data["fingerprint"] = None
        self.assertIn("Firmware", self.reasons()[LIGHT])
