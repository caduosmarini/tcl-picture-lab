"""Read an advertised Android wireless debugging port without contacting ADB."""

import asyncio
from ipaddress import IPv4Address

# The connection, pairing and legacy TCP services have distinct DNS-SD names.
# https://android.googlesource.com/platform/packages/modules/adb/+/refs/heads/main/docs/dev/adb_wifi.md
_SERVICE = "_adb-tls-connect._tcp.local."


def _cached_port(cache, address: IPv4Address) -> int | None:
    """Require a single live PTR -> SRV -> A chain for the configured TV."""
    from zeroconf import DNSAddress, DNSPointer, DNSService, current_time_millis

    now = current_time_millis()

    def records(name, kind):
        # A goodbye announcement may linger with a one-second TTL.
        return [
            item for item in cache.entries_with_name(name)
            if isinstance(item, kind) and item.ttl > 1 and not item.is_expired(now)
        ]

    matches = set()
    for pointer in records(_SERVICE, DNSPointer):
        instance = pointer.alias.lower()
        if not instance.endswith("." + _SERVICE):
            continue
        services = records(instance, DNSService)
        for service in services:
            addresses = {
                item.address for item in records(service.server, DNSAddress)
                if len(item.address) == 4
            }
            if address.packed not in addresses:
                continue
            if len(services) != 1 or len(addresses) != 1:
                return None
            port = service.port
            if type(port) is not int or not 1 <= port <= 65535 or port in (5037, 5555):
                return None
            matches.add((instance, port))
    if len(matches) != 1:
        return None
    return matches.pop()[1]


async def async_discover_wifi_port(hass, host: str | None) -> int | None:
    """Return an optional diagnostic for the already-bound Android TV IPv4.

    A network announcement is not proof of identity or authentication. Never
    change the ADB binding, trust a key or permit writes based on this value.
    """
    components = getattr(getattr(hass, "config", None), "components", ())
    if not isinstance(host, str) or "zeroconf" not in components:
        return None
    try:
        address = IPv4Address(host)
        if address.is_unspecified or address.is_loopback or address.is_multicast or address.is_reserved:
            return None
        from homeassistant.components.zeroconf import async_get_instance
        from zeroconf import Error as ZeroconfError
        from zeroconf.asyncio import AsyncServiceBrowser
    except (ImportError, ValueError):
        return None

    try:
        async with asyncio.timeout(1.75):
            zc = await async_get_instance(hass)
            if (port := _cached_port(zc.cache, address)) is not None:
                return port
            # Ask only for connection announcements. Never resolve arbitrary
            # names or retain device identifiers outside the shared HA cache.
            browser = AsyncServiceBrowser(zc, _SERVICE, handlers=[lambda **kwargs: None])
            try:
                await asyncio.sleep(1.25)
                return _cached_port(zc.cache, address)
            finally:
                await browser.async_cancel()
    except (ZeroconfError, ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
        # Optional discovery must not invalidate a picture or power snapshot.
        return None
