"""Exercise cleanup of obsolete buttons using a local Home Assistant registry stub."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from custom_components.tcl_picture_lab.const import DOMAIN


class RetiredButtonTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entries = {}
        self.entry = SimpleNamespace(entry_id="example")
        self.add = Mock()
        self.remove = Mock(side_effect=self.entries.pop)
        self.lookup = Mock(side_effect=self.find_entity)
        registry = SimpleNamespace(
            async_get_entity_id=self.lookup, async_get=self.entries.get, async_remove=self.remove,
        )
        self.enterContext(patch.dict(sys.modules, {
            "homeassistant.helpers": SimpleNamespace(entity_registry=SimpleNamespace(async_get=lambda hass: registry)),
        }))
        self.platform = importlib.import_module("custom_components.tcl_picture_lab.button")

    def find_entity(self, domain, platform, unique_id):
        for entity_id, entity in self.entries.items():
            if (entity_id.split(".")[0], entity.platform, entity.unique_id) == (domain, platform, unique_id):
                return entity_id
        return None

    def register(self, entity_id, unique_id, *, owner="example", platform=DOMAIN):
        self.entries[entity_id] = SimpleNamespace(
            unique_id=unique_id, platform=platform, config_entry_id=owner,
        )

    async def setup_buttons(self):
        await self.platform.async_setup_entry(None, self.entry, self.add)
        self.add.assert_not_called()

    async def test_removes_only_exact_retired_ids_including_renamed_buttons(self):
        keys = (
            "picture_menu", "sound_menu", "advanced_sound_menu", "cec_menu",
            "caption_menu", "audio_only", "equalizer_menu",
        )
        for index, key in enumerate(keys):
            self.register(f"button.renamed_{index}", f"example_{key}")
        self.register("button.other_tv", "second_sound_menu", owner="second")
        self.register("button.new_feature", "example_new_feature")
        self.register("sensor.same_suffix", "example_picture_menu")
        self.register("button.another_platform", "example_audio_only", platform="other")
        await self.setup_buttons()
        self.assertEqual(self.remove.call_count, len(keys))
        self.assertEqual(set(self.entries), {
            "button.other_tv", "button.new_feature", "sensor.same_suffix", "button.another_platform",
        })
        self.remove.reset_mock()
        await self.setup_buttons()
        self.remove.assert_not_called()

    async def test_mismatched_registry_entries_are_preserved(self):
        self.register("button.other_owner", "example_picture_menu", owner="second")
        self.register("button.other_id", "example_new_feature")
        self.register("button.other_platform", "example_picture_menu", platform="other")
        self.register("switch.other_domain", "example_picture_menu")
        self.lookup.side_effect = None
        for entity_id in (*self.entries, "button.missing", None):
            with self.subTest(entity_id=entity_id):
                self.lookup.return_value = entity_id
                await self.setup_buttons()
                self.remove.assert_not_called()
