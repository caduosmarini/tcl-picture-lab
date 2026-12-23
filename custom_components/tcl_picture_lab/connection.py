"""Read the TV's own network details without querying other devices."""

from ipaddress import ip_address
import re

from .const import CONF_ADB_ENTRY_ID

# Do not return interface dumps, SSIDs, ADB keys, pairing codes or peer lists.
NETWORK_COMMAND = (
    "ip -o -4 addr show scope global 2>/dev/null | "
    """awk '$2 ~ /^(eth|wlan)[0-9]+$/ {split($4, a, "/"); print $2 "=" a[1]}'; """
    "for p in service.adb.tls.port service.adb.tcp.port; do "
    """v=$(getprop "$p"); case "$v" in ''|*[!0-9]*) ;; *) echo "$p=$v" ;; esac; done"""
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
    ports = {"service.adb.tls.port": [], "service.adb.tcp.port": []}
    for line in lines:
        name, _, value = line.strip().partition("=")
        if name in ports:
            ports[name].append(_port(value))
        elif re.fullmatch(r"(wlan|eth)[0-9]+", name) and (address := _ip(value)):
            addresses.add(address)
    port, origin = None, None
    for name, label in (("service.adb.tls.port", "ADB Wi-Fi (TLS)"), ("service.adb.tcp.port", "ADB TCP")):
        if len(ports[name]) == 1 and ports[name][0]:
            port, origin = ports[name][0], label
            break
    return {"addresses": tuple(sorted(addresses)), "port": port, "origin": origin}


def connection_details(coordinator, entry):
    """Resolve the bound Android TV endpoint, never the optional ADB server."""
    if not coordinator.resolve_entity_id():
        return {}
    source = coordinator.hass.config_entries.async_get_entry(entry.data[CONF_ADB_ENTRY_ID])
    if source is None or source.domain != "androidtv":
        return {}
    configured = _ip(source.data.get("host"))
    configured_port = _port(source.data.get("port"))
    snapshot = coordinator.data or {}
    live = {}
    if coordinator.adb_active and snapshot.get("adb_entity_id") == coordinator.resolve_entity_id():
        live = snapshot.get("extras", {}).get("network", {})
    addresses = live.get("addresses", ())
    observed = configured if configured in addresses else addresses[0] if len(addresses) == 1 else None
    fallback = "Configuração ADB do Home Assistant"
    return {
        "tv_ip": (observed or configured, "TV" if observed else fallback),
        "debug_port": (live.get("port") or configured_port, live.get("origin") or fallback),
    }
