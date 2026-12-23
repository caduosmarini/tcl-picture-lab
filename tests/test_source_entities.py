"""Exercise source indicators through the Home Assistant binary sensor platform."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_extra_entities import CoordinatorEntityStub


SOURCES = ("HDMI1", "HDMI2", "HDMI3", "HDMI4", "tv", "apps")


class SourceEntityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        modules = {
            "homeassistant.components.binary_sensor": SimpleNamespace(BinarySensorEntity=object),
            "homeassistant.helpers.update_coordinator": SimpleNamespace(
                CoordinatorEntity=CoordinatorEntityStub,
            ),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        platform = importlib.import_module("custom_components.tcl_picture_lab.binary_sensor")
        self.coordinator = SimpleNamespace(
            device_info={},
            panel_active=True,
            writes_enabled=False,
            observation=SimpleNamespace(
                current_identified=True, input=SimpleNamespace(source="HDMI2"),
            ),
            data={"values": {"picture_mode": 51}},
        )
        entry = SimpleNamespace(entry_id="test_entry", runtime_data=self.coordinator)
        self.entities = []
        await platform.async_setup_entry(None, entry, self.entities.extend)
        self.entities = [entity for entity in self.entities if isinstance(entity, platform.ActiveSource)]
        self.assertCountEqual([entity.source for entity in self.entities], SOURCES)

    def test_only_current_source_is_on(self):
        for source in SOURCES:
            with self.subTest(source=source):
                self.coordinator.observation.input.source = source
                for entity in self.entities:
                    self.assertTrue(entity.available)
                    self.assertIs(entity.is_on, entity.source == source)

    def assert_sources_unavailable(self):
        for entity in self.entities:
            self.assertFalse(entity.available)
            self.assertIsNone(entity.is_on)

    def test_indicators_require_verified_input_active_panel_and_picture_mode(self):
        self.coordinator.observation.current_identified = False
        self.assert_sources_unavailable()
        self.coordinator.observation.current_identified = True

        self.coordinator.panel_active = False
        self.assert_sources_unavailable()
        self.coordinator.panel_active = True

        self.coordinator.data["values"] = {}
        self.assert_sources_unavailable()
        self.coordinator.data["values"]["picture_mode"] = 0
        self.assertTrue(all(entity.available for entity in self.entities))

        self.coordinator.observation.input.source = "unknown"
        self.assert_sources_unavailable()
        self.coordinator.observation = None
        self.assert_sources_unavailable()
