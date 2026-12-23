"""Offline simulations of Home Assistant's shared zeroconf cache and browser."""

import asyncio
from ipaddress import ip_address
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components.tcl_picture_lab import wifi_discovery as discovery


TV = "192.0.2.10"
OTHER = "192.0.2.11"
SERVICE = "_adb-tls-connect._tcp.local."
INSTANCE = "example." + SERVICE
SERVER = "example.local."


class Record(SimpleNamespace):
    ttl = 120
    expires = 2000

    def is_expired(self, now):
        return now >= self.expires


class Pointer(Record):
    pass


class Service(Record):
    pass


class Address(Record):
    pass


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.records = {}
        self.hass = SimpleNamespace(config=SimpleNamespace(components={"zeroconf"}))
        self.zc = SimpleNamespace(
            cache=SimpleNamespace(entries_with_name=lambda name: self.records.get(name.lower(), [])),
            async_close=AsyncMock(),
        )
        self.get_instance = AsyncMock(return_value=self.zc)
        self.cancel = AsyncMock()
        self.browser = Mock(return_value=SimpleNamespace(async_cancel=self.cancel))
        self.sleep = AsyncMock()
        self.enterContext(patch.object(discovery, "asyncio", SimpleNamespace(
            timeout=asyncio.timeout, sleep=self.sleep,
        )))
        self.enterContext(patch.dict(sys.modules, {
            "homeassistant.components.zeroconf": SimpleNamespace(async_get_instance=self.get_instance),
            "zeroconf": SimpleNamespace(
                DNSAddress=Address, DNSPointer=Pointer, DNSService=Service,
                Error=type("ZeroconfError", (Exception,), {}), current_time_millis=lambda: 1000,
            ),
            "zeroconf.asyncio": SimpleNamespace(AsyncServiceBrowser=self.browser),
        }))
        self.addCleanup(self.zc.async_close.assert_not_awaited)

    def announce(self, port=42000, ip=TV, label="example", service=SERVICE):
        instance = label + "." + service
        server = label + ".local."
        self.records.setdefault(service, []).append(Pointer(alias=instance.upper()))
        self.records[instance] = [Service(port=port, server=server)]
        self.records[server] = [Address(address=ip_address(ip).packed)]

    async def discover(self):
        return await discovery.async_discover_wifi_port(self.hass, TV)

    async def test_exact_live_ipv4_only_and_recheck_dynamic_port(self):
        self.announce()
        self.announce(41555, OTHER, "other")
        self.records[SERVER].append(Address(address=ip_address("2001:db8::1").packed))
        self.assertEqual(await self.discover(), 42000)
        self.records[INSTANCE][0].port = 43000
        self.assertEqual(await self.discover(), 43000)
        self.browser.assert_not_called()
        self.sleep.assert_not_awaited()

    async def test_miss_uses_only_the_connection_browser_and_always_closes_it(self):
        self.sleep.side_effect = lambda seconds: self.announce()
        self.assertEqual(await self.discover(), 42000)
        self.browser.assert_called_once()
        self.assertEqual(self.browser.call_args.args, (self.zc, SERVICE))
        self.cancel.assert_awaited_once_with()

    async def test_no_host_or_disabled_component_never_browses(self):
        for host in (None, True, 1, "", "tv.local", "192.0.2.10:5555", "127.0.0.1",
                     "0.0.0.0", "224.0.0.251", "2001:db8::1", "::ffff:192.0.2.10"):
            with self.subTest(host=host):
                self.assertIsNone(await discovery.async_discover_wifi_port(self.hass, host))
        self.hass.config.components.clear()
        self.assertIsNone(await self.discover())
        self.get_instance.assert_not_awaited()
        self.browser.assert_not_called()

    async def test_pairing_classic_and_other_addresses_never_authorize_a_port(self):
        self.announce(ip=OTHER)
        self.announce(42000, TV, "legacy", "_adb._tcp.local.")
        self.announce(43000, TV, "pairing", "_adb-tls-pairing._tcp.local.")
        self.records[SERVICE].append(Pointer(alias="pairing._adb-tls-pairing._tcp.local."))
        self.assertIsNone(await self.discover())
        self.cancel.assert_awaited_once_with()

    async def test_expiry_goodbye_and_malformed_records(self):
        for name in (SERVICE, INSTANCE, SERVER):
            for field, value in (("expires", 1000), ("ttl", 0), ("ttl", 1)):
                with self.subTest(name=name, field=field, value=value):
                    self.records.clear()
                    self.announce()
                    setattr(self.records[name][0], field, value)
                    self.assertIsNone(await self.discover())
        for port in (-1, 0, 5555, 5037, 65536, True, "42000", None):
            with self.subTest(port=port):
                self.records.clear()
                self.announce(port)
                self.assertIsNone(await self.discover())

    async def test_conflicting_addresses_services_or_instances_are_ambiguous(self):
        self.announce()
        self.records[SERVER].append(Address(address=ip_address(OTHER).packed))
        self.assertIsNone(await self.discover())
        self.records[SERVER].pop()
        self.records[INSTANCE].append(Service(port=43000, server=SERVER))
        self.assertIsNone(await self.discover())
        self.records[INSTANCE].pop()
        self.announce(label="another")
        self.assertIsNone(await self.discover())

    async def test_cancellation_propagates_and_timeout_is_optional(self):
        self.sleep.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.discover()
        self.cancel.assert_awaited_once()
        self.sleep.side_effect = TimeoutError()
        self.assertIsNone(await self.discover())
        self.assertEqual(self.cancel.await_count, 2)
        self.get_instance.side_effect = OSError()
        self.assertIsNone(await self.discover())
        with patch.dict(sys.modules, {"zeroconf": None}):
            self.assertIsNone(await self.discover())
