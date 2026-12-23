"""Verify the public diagnostics for HTTP state without a TV or Home Assistant."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_extra_entities import CoordinatorEntityStub


PROFILE = "Perfil da entrada atual"
LIGHT = "Brilho automático por luz ambiente (SDR)"
ROUTE = "Saída de áudio"
MODE = "Modo de imagem (experimental)"


class DiagnosticReasonTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(sys.modules, {
            "homeassistant.components.sensor": SimpleNamespace(SensorEntity=object),
            "homeassistant.const": SimpleNamespace(EntityCategory=SimpleNamespace(DIAGNOSTIC="diagnostic")),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(CoordinatorEntity=CoordinatorEntityStub),
        }))
        self.sensor = importlib.import_module("custom_components.tcl_picture_lab.sensor")
        self.extras = {
            "audio_route": "ARC/eARC", "light_status": "ok", "hdmi_in_focus": True,
            "addresses": ["192.0.2.12"], "private_payload": "hidden-sentinel",
        }
        self.data = {
            "status": "ok", "screen_confirmed_on": True, "firmware": "V8-T653T01-LF1V632",
            "wifi_port": 43210, "values": {"picture_mode": 0, "backlight": 50},
            "extras": self.extras, "password": "hidden-sentinel",
        }
        self.enabled = {"picture_mode", "audio_route", "auto_light"}
        self.coordinator = SimpleNamespace(
            data=self.data, device_info={}, writes_enabled=True, panel_active=True,
            client=SimpleNamespace(host="192.0.2.12", password="hidden-sentinel"),
            preset_names=(), presets=SimpleNamespace(to_data=lambda: {"presets": []}),
            last_preset_result=None, direct_available=True,
            observation=SimpleNamespace(
                input=SimpleNamespace(raw_input="HW16", source="HDMI2", signal="sdr"),
                current_identified=True, video_context=SimpleNamespace(known=True),
            ),
            selection_method=Mock(return_value="http"), extra_available=self.enabled.__contains__,
        )
        self.status = self.sensor.PictureStatus(self.coordinator, "example")

    def reasons(self):
        attrs = self.status.extra_state_attributes
        for private in ("hidden-sentinel", "192.0.2.12", "43210"):
            self.assertNotIn(private, str(attrs))
        found = attrs["motivos_indisponibilidade"]
        self.assertTrue(all(isinstance(reason, str) and reason.strip() for reason in found.values()))
        return found

    def test_report_only_confirmed_http_controls(self):
        self.assertEqual(self.status.native_value, "ok")
        self.assertEqual(self.status.extra_state_attributes["metodos_selecao"],
                         {ROUTE: "http", "Modo de imagem": "http"})
        self.assertIn("Nenhum perfil", self.reasons()[PROFILE])
        self.coordinator.preset_names = ("Noite",)
        self.assertEqual(self.reasons(), {})
        self.enabled.clear()
        self.assertEqual(self.status.extra_state_attributes["metodos_selecao"], {})
        self.assertIn("HTTP", self.reasons()[ROUTE])
        self.extras["hdmi_in_focus"] = False
        self.assertIn("primeiro plano", self.reasons()[MODE])
        self.coordinator.observation.input.source = "tv"
        self.assertIn("HDMI", self.reasons()[MODE])

    def test_unknown_context_does_not_block_audio_route(self):
        self.enabled.discard("auto_light")
        self.coordinator.observation.input.signal = "unknown"
        self.coordinator.observation.video_context.known = False
        self.extras["light_status"] = "saturated"
        reasons = self.reasons()
        self.assertIn("sinal de vídeo", reasons[PROFILE])
        self.assertIn("SDR", reasons[LIGHT])
        self.assertIn("saturado", reasons[LIGHT])
        self.assertNotIn(ROUTE, reasons)
        self.enabled.discard("picture_mode")
        self.coordinator.observation = None
        self.assertIn("Entrada", self.reasons()[PROFILE])
        self.assertNotIn(ROUTE, self.reasons())

    def test_missing_readings_are_not_reported_as_http_failures(self):
        self.enabled.clear()
        self.extras.clear()
        self.assertIn("indisponível", self.reasons()[LIGHT])
        self.assertIn("saída única", self.reasons()[ROUTE])
        self.extras["light_status"] = "stale"
        self.assertIn("desatualizada", self.reasons()[LIGHT])
        self.extras["light_status"] = "ok"
        del self.data["values"]["backlight"]
        self.assertIn("painel", self.reasons()[LIGHT])
        del self.data["values"]["picture_mode"]
        self.assertIn("Modo", self.reasons()[PROFILE])

    def test_global_gates_take_priority_over_previous_readings(self):
        self.enabled.clear()
        self.coordinator.writes_enabled = False
        self.assertTrue(all("desativados" in value for value in self.reasons().values()))
        self.coordinator.writes_enabled = True
        self.coordinator.panel_active = False
        self.assertTrue(all("HTTP" in value for value in self.reasons().values()))
        self.data["screen_confirmed_on"] = False
        self.assertTrue(all("tela" in value for value in self.reasons().values()))
        self.enabled.add("auto_light")
        self.assertNotIn(LIGHT, self.reasons())
        self.data["screen_confirmed_on"] = True
        self.coordinator.panel_active = True
        self.data["firmware"] = None
        self.assertIn("Firmware", self.reasons()[ROUTE])

    def test_address_and_wireless_debug_port_have_distinct_sources(self):
        def connection(key):
            return self.sensor.ConnectionSensor(
                self.coordinator, SimpleNamespace(entry_id="example"), key, key, None
            )
        ip, port = connection("tv_ip"), connection("debug_port")
        self.assertEqual(ip.native_value, "192.0.2.12")
        self.assertEqual(ip.extra_state_attributes, {"origem": "TV"})
        self.assertEqual(port.native_value, 43210)
        self.coordinator.panel_active = False
        self.assertFalse(port.available)
        self.assertEqual(ip.extra_state_attributes, {"origem": "Configuração HTTP"})
        self.coordinator.panel_active = True
        for bad in (0, 5037, 5555, True, -1, "43210", 65536, None):
            self.data["wifi_port"] = bad
            self.assertFalse(port.available)
            self.assertIsNone(port.native_value)
        self.coordinator.client.host = "http://tv:hidden-sentinel@192.0.2.12"
        self.assertFalse(ip.available)
        self.assertIsNone(ip.native_value)
        self.assertEqual(ip.extra_state_attributes, {})
