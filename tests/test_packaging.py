"""Validate the repository layout without Home Assistant or HACS installed."""

import importlib
import json
from pathlib import Path
import re
import struct
import unittest
from urllib.parse import urlparse

from custom_components.tcl_picture_lab.const import DOMAIN


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / DOMAIN


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def translation_keys(value):
    """Return leaf key paths so translated strings may differ by language."""
    if isinstance(value, dict):
        return {
            (key, *path)
            for key, child in value.items()
            for path in translation_keys(child)
        }
    if isinstance(value, str) and value.strip():
        return {()}
    raise ValueError("Expected a nonempty translated string")


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.manifest = read_json(COMPONENT / "manifest.json")
        self.hacs = read_json(ROOT / "hacs.json")

    def test_hacs_component_layout(self):
        domains = [p.name for p in (ROOT / "custom_components").iterdir() if p.is_dir()]
        self.assertEqual(domains, [DOMAIN])
        self.assertFalse(self.hacs.get("content_in_root", False))
        self.assertFalse(self.hacs.get("zip_release", False))
        self.assertEqual(self.hacs["name"], self.manifest["name"])
        for filename in ("__init__.py", "config_flow.py", "services.yaml", "strings.json"):
            self.assertTrue((COMPONENT / filename).is_file(), filename)

    def test_manifest_identifies_installable_integration(self):
        self.assertEqual(self.manifest["domain"], DOMAIN)
        self.assertRegex(self.manifest["version"], r"^\d+\.\d+\.\d+(?:[a-z0-9.-]+)?$")
        self.assertIs(self.manifest["config_flow"], True)
        self.assertEqual(self.manifest["iot_class"], "local_polling")
        self.assertEqual(self.manifest["integration_type"], "device")
        self.assertIn("androidtv", self.manifest["dependencies"])
        self.assertEqual(self.manifest["requirements"], [])

    def test_repository_metadata_is_consistent(self):
        documentation = urlparse(self.manifest["documentation"])
        issues = urlparse(self.manifest["issue_tracker"])
        self.assertEqual(documentation.scheme, "https")
        self.assertEqual(issues.scheme, "https")
        self.assertEqual(documentation.netloc, "github.com")
        self.assertEqual(issues.netloc, "github.com")
        repo = documentation.path.strip("/").split("/")[:2]
        self.assertEqual(len(repo), 2)
        self.assertEqual(issues.path.rstrip("/"), "/" + "/".join(repo) + "/issues")
        self.assertTrue(self.manifest["codeowners"])
        self.assertTrue(all(re.fullmatch(r"@[\w-]+(?:/[\w-]+)?", owner) for owner in self.manifest["codeowners"]))
        self.assertRegex(self.hacs["homeassistant"], r"^\d{4}\.\d+\.\d+$")
        # Android Debug Bridge must support action responses (HA 2026.10+).
        self.assertGreaterEqual(tuple(map(int, self.hacs["homeassistant"].split("."))), (2026, 10, 0))

    def test_platform_modules_exist(self):
        integration = importlib.import_module(f"custom_components.{DOMAIN}")
        self.assertCountEqual(
            integration.PLATFORMS, ("binary_sensor", "button", "number", "select", "sensor", "switch")
        )
        for platform in integration.PLATFORMS:
            self.assertTrue((COMPONENT / f"{platform}.py").is_file(), platform)

    def test_icon_dimensions(self):
        for filename, size in (("icon.png", 256), ("icon@2x.png", 512)):
            with self.subTest(filename=filename):
                data = (COMPONENT / "brand" / filename).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(data[12:16], b"IHDR")
                self.assertEqual(struct.unpack(">II", data[16:24]), (size, size))

    def test_translation_keys_match_config_and_options(self):
        expected = translation_keys(read_json(COMPONENT / "strings.json"))
        for locale in ("en", "pt-BR"):
            with self.subTest(locale=locale):
                self.assertEqual(
                    translation_keys(read_json(COMPONENT / "translations" / f"{locale}.json")),
                    expected,
                )


if __name__ == "__main__":
    unittest.main()
