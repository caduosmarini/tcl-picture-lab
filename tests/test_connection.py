"""Offline tests for the TV's reported and configured ADB endpoint."""

import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from custom_components.tcl_picture_lab.connection import (
    NETWORK_COMMAND, _FRAMEWORK_SHA256, connection_details, parse_network,
)
from custom_components.tcl_picture_lab.const import CONF_ADB_ENTRY_ID
from custom_components.tcl_picture_lab.features import parse_extras


# Documentation address blocks only. The ADB server is separate from the TV.
CONFIGURED_IP = "192.0.2.10"
LIVE_IP = "198.51.100.20"
SERVER_IP = "203.0.113.30"
CONFIG = "Configuração ADB do Home Assistant"
TLS = "service.adb.tls.port"
TCP = "service.adb.tcp.port"
SHELL = shutil.which("sh")
if not SHELL and os.name == "nt" and "ProgramFiles" in os.environ:
    SHELL = shutil.which("sh.exe", path=str(Path(os.environ["ProgramFiles"]) / "Git" / "bin"))


class NetworkTests(unittest.TestCase):
    def test_validates_interface_names_and_normalizes_addresses(self):
        result = parse_network([
            f"  wlan0={LIVE_IP}\r", f"eth1={LIVE_IP}", f"wlan10={CONFIGURED_IP}",
            f"wlan={SERVER_IP}", f"tun0={SERVER_IP}", f"wlan0.extra={SERVER_IP}",
            "wlan1=invalid", "eth2=192.0.2.10/24", "eth3=2001:db8::1%eth3", "unrecognized",
        ])
        self.assertEqual(result, {"addresses": (CONFIGURED_IP, LIVE_IP), "port": None, "origin": None})

    def test_invalid_or_duplicate_property_is_not_a_port(self):
        for value in ("", "-1", "0", "65536", "123456", "12.5", "12 34", "+22", "true", "42=value"):
            with self.subTest(value=value):
                self.assertEqual(parse_network([f"{TLS}={value}"]), {
                    "addresses": (), "port": None, "origin": None,
                })
        self.assertIsNone(parse_network([f"{TCP}=5000", f"{TCP}=5000"])["port"])
        self.assertEqual(parse_network([f"{TLS}=42000", f"{TLS}=42001", f"{TCP}=5555"]), {
            "addresses": (), "port": None, "origin": None,
        })
        for port in (1, 65535):
            self.assertEqual(parse_network([f"{TLS}={port}"])["port"], port)

    def test_only_reads_the_network_frame_in_a_complete_snapshot(self):
        sample = (
            f"TCL_HDMI\neth0={SERVER_IP}\nTCL_AUDIO\n{TCP}=5037\nTCL_LIGHT\n"
            f"TCL_NETWORK\nwlan0={LIVE_IP}\n{TLS}=42000\nTCL_END"
        )
        self.assertEqual(parse_extras(sample)["network"], {
            "addresses": (LIVE_IP,), "port": 42000, "origin": "ADB Wi-Fi (TLS)",
        })
        for incomplete in (sample.removesuffix("TCL_END"), sample.replace("TCL_NETWORK", ""),
                           sample.replace("TCL_NETWORK", "TCL_NETWORK\nTCL_NETWORK")):
            with self.assertRaises(ValueError):
                parse_extras(incomplete)

    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    def test_shell_only_returns_tv_interfaces_and_numeric_debug_properties(self):
        script = (
            'ip() { test "$*" = "-o -4 addr show scope global" && cat; }; '
            'settings() { test "$*" = "get global adb_wifi_enabled" && echo 1; }; '
            'getprop() { case "$1" in service.adb.tls.port) echo 42000 ;; '
            '*) echo unexpected >&2 ;; esac; }; '
            + NETWORK_COMMAND
        )
        sample = (
            f"1: wlan0    inet {LIVE_IP}/24 brd 198.51.100.255 scope global wlan0\n"
            f"2: eth1    inet {CONFIGURED_IP}/24 scope global eth1\n"
            f"3: tun0    inet {SERVER_IP}/24 scope global tun0\n"
        )
        result = subprocess.run(
            [SHELL, "-c", script], input=sample, text=True, capture_output=True, check=True, timeout=5,
        )
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"wlan0={LIVE_IP}", f"eth1={CONFIGURED_IP}", f"{TLS}=42000"])

    @unittest.skipUnless(SHELL, "Requires a local POSIX shell")
    def test_framework_getter_when_tls_property_hidden(self):
        script = (
            'ip() { :; }; settings() { echo "$enabled"; }; '
            'getprop() { if [ "$1" = ro.build.version.sdk ]; then echo "$sdk"; fi; }; '
            'sha256sum() { echo "$digest  /system/framework/framework.jar"; }; '
            'service() { case "$*" in list) echo "8 adb: [$descriptor]" ;; '
            ' "call adb 10") echo getter >&2; printf "%s\\n" "$parcel" ;; '
            ' *) echo unexpected >&2 ;; esac; }; ' + NETWORK_COMMAND
        )
        valid = dict(enabled="1", sdk="34", digest=_FRAMEWORK_SHA256, descriptor="android.debug.IAdbManager",
                     parcel="Result: Parcel(\t00000000 0000a410   '........')")
        for changes, called, expected in (
            ({}, True, 42000),
            ({"enabled": "0"}, False, None), ({"sdk": "35"}, False, None),
            ({"digest": "0" * 64}, False, None), ({"descriptor": "other"}, False, None),
            ({"parcel": "Result: Parcel(00000001 0000a410)"}, True, None),
            ({"parcel": "Result: Parcel(00000000 ffffffff)"}, True, None),
            ({"parcel": "Result: Parcel(00000000 00000000)"}, True, None),
            ({"parcel": "Result: Parcel(00000000 0000a410 00000000)"}, True, None),
            ({"parcel": "Permission denied"}, True, None),
        ):
            with self.subTest(changes=changes):
                result = subprocess.run([SHELL, "-c", script], env={**os.environ, **valid, **changes},
                                        text=True, capture_output=True, timeout=5, check=True)
                self.assertEqual(result.stderr.strip(), "getter" if called else "")
                self.assertEqual(parse_network(result.stdout.splitlines())["port"], expected)
                self.assertNotIn("Permission", result.stdout)


class ConnectionDetailsTests(unittest.TestCase):
    def setUp(self):
        self.entry = SimpleNamespace(data={CONF_ADB_ENTRY_ID: "bound_entry"})
        self.source = SimpleNamespace(domain="androidtv", data={
            "host": CONFIGURED_IP, "port": "5555", "adb_server_ip": SERVER_IP, "adb_server_port": 5037,
        })
        self.lookup = Mock(return_value=self.source)
        self.coordinator = SimpleNamespace(
            hass=SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=self.lookup)),
            resolve_entity_id=Mock(return_value="media_player.tv_adb"),
            adb_active=True, data={"adb_entity_id": "media_player.tv_adb", "extras": {}},
        )
        self.configured = {"tv_ip": (CONFIGURED_IP, CONFIG), "debug_port": (None, None)}

    def read(self, *lines):
        self.coordinator.data["extras"]["network"] = parse_network(lines)
        return connection_details(self.coordinator, self.entry)

    def test_live_port_priority_and_source_are_independent_of_ip(self):
        for ports, expected in (
            ([f"{TCP}=5556", f"{TLS}=42000"], (42000, "ADB Wi-Fi (TLS)")),
            ([f"{TLS}=42000", f"{TCP}=5556"], (42000, "ADB Wi-Fi (TLS)")),
            ([f"{TLS}=0", f"{TCP}=5556"], (None, None)),
            ([f"{TCP}=5555"], (None, None)),
            (["wirelessPortHex=0000a410", f"{TCP}=5555"], (42000, "ADB Wi-Fi (TLS)")),
            (["wirelessPortHex=0000a410", f"{TLS}=42004"], (None, None)),
            (["service.adb.pairing.port=42123"], (None, None)),
            ([f"{TLS}=-1", f"{TCP}=0"], (None, None)),
            ([], (None, None)),
        ):
            with self.subTest(ports=ports):
                self.assertEqual(self.read(f"wlan0={LIVE_IP}", *ports), {
                    "tv_ip": (LIVE_IP, "TV"), "debug_port": expected,
                })
        self.assertEqual(self.read(f"{TCP}=5556"), {
            "tv_ip": (CONFIGURED_IP, CONFIG), "debug_port": (None, None),
        })

    def test_ambiguous_addresses_require_a_match_or_fall_back_to_configuration(self):
        self.assertEqual(self.read(f"eth0={CONFIGURED_IP}", f"wlan0={LIVE_IP}")["tv_ip"],
                         (CONFIGURED_IP, "TV"))
        unrelated = ["eth0=192.0.2.99", f"wlan0={LIVE_IP}"]
        self.assertEqual(self.read(*unrelated)["tv_ip"], (CONFIGURED_IP, CONFIG))
        self.source.data["host"] = "tv.example"
        self.assertIsNone(self.read(*unrelated)["tv_ip"][0])
        self.assertEqual(self.read(f"eth0={LIVE_IP}", f"wlan0={LIVE_IP}")["tv_ip"], (LIVE_IP, "TV"))

    def test_missing_device_address_or_port_never_uses_server_endpoint(self):
        self.source.data.pop("host")
        self.source.data.pop("port")
        details = self.read()
        self.assertIsNone(details["tv_ip"][0])
        self.assertIsNone(details["debug_port"][0])
        self.assertEqual(self.read(f"eth0={LIVE_IP}", f"{TCP}=5556"), {
            "tv_ip": (LIVE_IP, "TV"), "debug_port": (None, None),
        })

    def test_invalid_configuration_and_ipv6_normalization(self):
        for host, port in ((None, None), (True, False), ("tv.example", True), ("", 0), (1234, 65536),
                           ("2001:db8::1%wlan0", -1), ("192.0.2.10:5555", 1.5)):
            with self.subTest(host=host, port=port):
                self.source.data.update(host=host, port=port)
                details = self.read()
                self.assertIsNone(details["tv_ip"][0])
                self.assertIsNone(details["debug_port"][0])
        self.source.data.update(host="2001:0db8::0010", port=65535)
        self.assertEqual(self.read(), {"tv_ip": ("2001:db8::10", CONFIG), "debug_port": (None, None)})

    def test_missing_binding_or_non_androidtv_entry_hides_both_values(self):
        self.coordinator.resolve_entity_id.return_value = None
        self.assertEqual(self.read(f"wlan0={LIVE_IP}", f"{TLS}=42000"), {})
        self.lookup.assert_not_called()
        self.coordinator.resolve_entity_id.return_value = "media_player.tv_adb"
        self.lookup.return_value = None
        self.assertEqual(self.read(), {})
        self.lookup.assert_called_once_with("bound_entry")
        self.source.domain = "cast"
        self.lookup.return_value = self.source
        self.assertEqual(self.read(f"eth0={LIVE_IP}", f"{TCP}=5556"), {})

    def test_sleep_rename_and_missing_snapshot_never_reuse_old_live_values(self):
        cached = [f"eth0={LIVE_IP}", f"{TLS}=42000"]
        self.coordinator.adb_active = False
        self.assertEqual(self.read(*cached), self.configured)
        self.coordinator.adb_active = True
        self.coordinator.resolve_entity_id.return_value = "media_player.renamed"
        self.assertEqual(self.read(*cached), self.configured)
        self.coordinator.data["adb_entity_id"] = "media_player.renamed"
        self.assertEqual(self.read(*cached)["debug_port"], (42000, "ADB Wi-Fi (TLS)"))
        self.coordinator.data = None
        self.assertEqual(connection_details(self.coordinator, self.entry), self.configured)
