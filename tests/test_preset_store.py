import copy
import json
import unittest

from custom_components.tcl_picture_lab.context import ContextError, Preset, VideoContext
from custom_components.tcl_picture_lab.preset_store import PresetCollection

SDR = VideoContext("HDMI1", "sdr", 0)
HDR = VideoContext("HDMI1", "hdr10", 0)
DV = VideoContext("HDMI1", "dolby_vision", 0)
SDR_HDMI2 = VideoContext("HDMI2", "sdr", 0)
SDR_MODE2 = VideoContext("HDMI1", "sdr", 2)
APP = VideoContext("apps", "sdr", 0, "com.netflix.ninja")


class PresetStoreTests(unittest.TestCase):
    def test_store_and_retrieve_distinct_contexts(self):
        collection = PresetCollection()
        distinct = (SDR, HDR, DV, SDR_HDMI2, SDR_MODE2, APP)
        for index, context in enumerate(distinct):
            collection.put(Preset("Cinema", context, {"backlight": index}))
        for index, context in enumerate(distinct):
            self.assertEqual(collection.names(context), ("Cinema",))
            self.assertEqual(collection.get("Cinema", context).values["backlight"], index)

    def test_duplicate_requires_explicit_replacement(self):
        collection = PresetCollection()
        collection.put(Preset("Cinema", SDR, {"backlight": 10}))
        replacement = Preset("Cinema", SDR, {"backlight": 40})
        with self.assertRaises(ValueError):
            collection.put(replacement)
        self.assertEqual(collection.get("Cinema", SDR).values["backlight"], 10)
        collection.put(replacement, replace=True)
        self.assertEqual(collection.get("Cinema", SDR), replacement)

    def test_remove_only_target_context(self):
        collection = PresetCollection()
        collection.put(Preset("Cinema", SDR, {"backlight": 10}))
        collection.put(Preset("Cinema", HDR, {"backlight": 80}))
        self.assertEqual(collection.remove("Cinema", SDR).values["backlight"], 10)
        with self.assertRaises(KeyError):
            collection.get("Cinema", SDR)
        self.assertEqual(collection.names(SDR), ())
        self.assertEqual(collection.names(HDR), ("Cinema",))

    def test_round_trip_is_json_safe_and_deterministic(self):
        collection = PresetCollection()
        for name, context in (("Filme", APP), ("Noite", SDR), ("Dia", SDR), ("Cinema", DV)):
            collection.put(Preset(name, context, {"contrast": 67, "backlight": 42}))
        exported = collection.to_data()
        restored = PresetCollection.from_data(json.loads(json.dumps(exported)))
        self.assertEqual(restored.to_data(), exported)
        self.assertEqual(restored.names(SDR), ("Dia", "Noite"))

    def test_export_does_not_change_stored_preset(self):
        collection = PresetCollection()
        collection.put(Preset("Cinema", SDR, {"backlight": 10}))
        exported = collection.to_data()
        exported["presets"][0]["values"]["backlight"] = 99
        self.assertEqual(collection.get("Cinema", SDR).values["backlight"], 10)

    def test_import_rejects_duplicate_exact_key(self):
        collection = PresetCollection()
        collection.put(Preset("Cinema", SDR, {"backlight": 35}))
        data = collection.to_data()
        data["presets"].append(copy.deepcopy(data["presets"][0]))
        with self.assertRaises(ValueError):
            PresetCollection.from_data(data)

    def test_malformed_data_rejected(self):
        for data in (None, {}, {"version": True, "presets": []}, {"version": 2, "presets": []}, {"version": 1, "presets": {}}, {"version": 1, "presets": [{}]}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                PresetCollection.from_data(data)

        collection = PresetCollection()
        collection.put(Preset("Cinema", SDR, {"backlight": 35}))
        data = collection.to_data()
        data["presets"][0]["context"]["signal"] = "unknown"
        with self.assertRaises(ContextError):
            PresetCollection.from_data(data)
