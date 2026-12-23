"""Show the bound TV's connection diagnostics without modifying its transport."""

from ipaddress import ip_address
import re

from .const import CONF_ADB_ENTRY_ID
from .wifi_discovery import async_discover_wifi_port

# The Android TV WirelessDebuggingFragment calls IAdbManager.getAdbWirelessPort.
# Transaction numbers are NOT stable. Verified against the actual Android 14
# framework's IAdbManager.Stub on the G08. Never call this on an unknown build.
_FRAMEWORK_SHA256 = "53a7ccba294c3350ec645de384b7d2c889e04b6c76d8e2990c9db78e4c5f381a"
_PORT_GETTER = (
    '[ "$(getprop ro.build.version.sdk)" = 34 ] && '
    f'[ "$(sha256sum /system/framework/framework.jar | cut -c 1-64)" = {_FRAMEWORK_SHA256} ] && '
    r"service list | grep -E '^[0-9]+[[:space:]]+adb: \[android\.debug\.IAdbManager\]$' >/dev/null"
)
# Do not return interface dumps, SSIDs, ADB keys, pairing codes or peer lists.
# Keep only the two-word Binder success reply, without its ASCII preview.
NETWORK_COMMAND = (
    "ip -o -4 addr show scope global 2>/dev/null | "
    """awk '$2 ~ /^(eth|wlan)[0-9]+$/ {split($4, a, "/"); print $2 "=" a[1]}'; """
    'if [ "$(settings get global adb_wifi_enabled)" = 1 ]; then '
    'v=$(getprop service.adb.tls.port); '
    """if echo "$v" | grep -Eq '^[1-9][0-9]{0,4}$'; then echo "service.adb.tls.port=$v"; """
    f"elif {_PORT_GETTER}; then "
    r"""service call adb 10 | sed -nE "s/^Result: Parcel\([[:space:]]*00000000[[:space:]]+"""
    r"""([0-9a-fA-F]{8})[[:space:]]*('.{8}')?\)$/wirelessPortHex=\1/p"; fi; fi"""
)


def _ip(value):
    if not isinstance(value, str) or "%" in value:
        return None
    try:
        address = ip_address(value)
    except ValueError:
        return None
    if address.is_unspecified or address.is_multicast or address.is_loopback:
        return None
    return str(address)


def _port(value):
    if type(value) not in (int, str) or not re.fullmatch("[0-9]{1,5}", str(value)):
        return None
    return int(value) if 1 <= int(value) <= 65535 else None


def parse_network(lines):
    """Only keep unambiguous numeric fields reported by Android."""
    addresses = set()
    ports = []
    for line in lines:
        name, _, value = line.strip().partition("=")
        if name == "service.adb.tls.port":
            ports.append(_port(value))
        elif name == "wirelessPortHex":
            ports.append(_port(int(value, 16)) if re.fullmatch("[0-9a-fA-F]{8}", value) else None)
        elif re.fullmatch(r"(wlan|eth)[0-9]+", name) and (address := _ip(value)):
            addresses.add(address)
    port = ports[0] if len(ports) == 1 else None
    origin = "ADB Wi-Fi (TLS)" if port else None
    return {"addresses": tuple(sorted(addresses)), "port": port, "origin": origin}


async def add_offline_diagnostics(coordinator, source_id, snapshot):
    """An mDNS observation may explain an outage but never authorizes a command."""
    bound = snapshot["adb_entity_id"]
    if not source_id or not bound or bound != coordinator.resolve_entity_id():
        return
    if snapshot["status"] not in ("adb_unavailable", "adb_state_missing", "adb_off", "adb_standby", "adb_unknown"):
        return
    source = coordinator.hass.config_entries.async_get_entry(source_id)
    if not source or source.domain != "androidtv":
        return
    host = _ip(source.data.get("host"))
    port = await async_discover_wifi_port(coordinator.hass, host)
    if host and port and coordinator.resolve_entity_id() == bound:
        snapshot["advertised_endpoint"] = (host, port)


def connection_details(coordinator, entry):
    """Resolve the bound Android TV endpoint, never the optional ADB server."""
    bound = coordinator.resolve_entity_id()
    if not bound:
        return {}
    source = coordinator.hass.config_entries.async_get_entry(entry.data[CONF_ADB_ENTRY_ID])
    if source is None or source.domain != "androidtv":
        return {}
    configured = _ip(source.data.get("host"))
    snapshot = coordinator.data or {}
    live = {}
    if snapshot.get("adb_entity_id") == bound:
        if coordinator.adb_active:
            live = snapshot.get("extras", {}).get("network", {})
        elif (endpoint := snapshot.get("advertised_endpoint")) and endpoint[0] == configured:
            live = {"port": endpoint[1], "origin": "Anúncio Wi-Fi (mDNS)"}
    addresses = live.get("addresses", ())
    observed = configured if configured in addresses else addresses[0] if len(addresses) == 1 else None
    fallback = "Configuração ADB do Home Assistant"
    return {
        "tv_ip": (observed or configured, "TV" if observed else fallback),
        # The transport used by Home Assistant can be classic ADB on TCP 5555.
        # Its port cannot tell us whether wireless debugging is active.
        "debug_port": (live.get("port"), live.get("origin")),
    }
