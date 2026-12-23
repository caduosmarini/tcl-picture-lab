"""Read Android TV hardware and CEC state and verify narrowly scoped changes."""

import asyncio
import re
from urllib.parse import quote

from custom_components.tcl_picture_lab.context import ContextError
from .protocol import Shell
from .source_probe import SourceProbe

_SERVICE = "com.tcl.tvinput/.TvPassThroughService/"
_HARDWARE = r"com\.tcl\.tvinput/\.TvPassThroughService/HW[0-9]+"
_PORT_NAMES = ("HDMI1", "HDMI2", "HDMI3", "HDMI4")
_PORT_STATES = ("Conectada", "Em espera ou indeterminada", "Desconectada")
_CEC_WRITABLE = {
    "wake_on_play": "tv_wake_on_one_touch_play",
    "standby_on_sleep": "tv_send_standby_on_sleep",
}
_CEC_FLAGS = {
    **_CEC_WRITABLE,
    "cec_enabled": "hdmi_cec_enabled",
    "volume_control": "volume_control_enabled",
}
_CEC_COMMAND = (
    "dumpsys hdmi_control | grep -E '^[[:space:]]*(mIsCecAvailable:|"
    "mSystemAudioActivated:|mArcEstablished:|eARC local device:|("
    + "|".join(_CEC_FLAGS.values()) + r") \(int\):)'"
)
# Filter on the device. Exclude addresses, app sessions, names and CEC history.
HDMI_COMMAND = (
    _CEC_COMMAND + "; "
    "dumpsys tv_input | sed -nE '"
    r"s/^[[:space:]]*TvInputHardwareInfo \{id=([0-9]+), type=9, [^}]*hdmi_port=([1-4]),[^}]*\}$/"
    r"TvInputHardwareInfo {id=\1, type=9, hdmi_port=\2}/p; "
    rf"s@^[[:space:]]*({_HARDWARE}): info: TvInputInfo\{{id=({_HARDWARE}), [^}}]*\}}; state: ([0-2])$@"
    r"\1: \2; state: \3@p; "
    rf"s@^[[:space:]]*([0-9]+: {_HARDWARE})$@\1@p'"
)


def _ports(text: str) -> dict[str, tuple[str, str]]:
    """Require a one-to-one hardware, input ID and TvInputState mapping."""
    lines = [line.strip() for line in text.splitlines()]
    hardware = []
    mappings = []
    states = []
    for line in lines:
        if match := re.fullmatch(
            r"TvInputHardwareInfo \{id=([0-9]+), type=9, [^}]*hdmi_port=([1-4])(?:,[^}]*)?\}", line
        ):
            hardware.append(match.groups())
        elif match := re.fullmatch(rf"([0-9]+): ({_HARDWARE})", line):
            mappings.append(match.groups())
        elif match := re.fullmatch(
            rf"({_HARDWARE}): (?:info: TvInputInfo\{{id=\1, [^}}]*\}}|\1); state: ([0-2])", line
        ):
            states.append(match.groups())

    ports = {}
    for device, port in hardware:
        if sum(d == device or p == port for d, p in hardware) != 1:
            continue
        raw = f"{_SERVICE}HW{device}"
        if [(d, r) for d, r in mappings if d == device or r == raw] != [(device, raw)]:
            continue
        # cable_connection_status is a different enum and may be unreliable.
        matches = [s for r, s in states if r == raw]
        if len(matches) == 1:
            ports[f"HDMI{port}"] = (raw, _PORT_STATES[int(matches[0])])
    return ports


def parse_hdmi(text: str) -> dict[str, str | bool | None]:
    """Keep unsupported, ambiguous or unconfirmed fields unavailable."""
    ports = _ports(text)
    result = {key.lower(): ports[key][1] if key in ports else None for key in _PORT_NAMES}
    lines = [line.strip() for line in text.splitlines()]

    def flag(prefix, pattern, enabled):
        matches = [line[len(prefix):] for line in lines if line.startswith(prefix)]
        if len(matches) == 1 and (match := re.fullmatch(pattern, matches[0])):
            return match[1] == enabled
        return None

    for key, field in (
        ("arc", "mArcEstablished"),
        ("system_audio", "mSystemAudioActivated"),
        ("cec_available", "mIsCecAvailable"),
    ):
        result[key] = flag(f"{field}: ", r"(true|false)", "true")
    result["earc"] = flag("eARC local device: TX, mEarcStatus: ", r"([0-3])", "3")
    for key, field in _CEC_FLAGS.items():
        result[key] = flag(f"{field} (int): ", r"([01]) \(default: [01]\) \[modifiable\]", "1")
    return result


def selectable_ports(text: str, input_map: dict) -> tuple[str, ...]:
    """Exclude missing, disconnected and explicitly unmapped inputs."""
    ports = _ports(text)
    return tuple(
        key for key in _PORT_NAMES if key in ports and ports[key][1] != _PORT_STATES[2]
        and (not input_map or input_map.get(ports[key][0].rsplit("/", 1)[-1]) == key)
    )


async def select_hdmi(shell: Shell, probe: SourceProbe, target: str) -> str:
    """Open one registered TCL physical input and verify the resulting source."""
    if target not in _PORT_NAMES:
        raise ValueError("Entrada HDMI inválida.")
    try:
        if (await probe.observe_source()).source == target:
            return target
    except ContextError as error:
        raise ValueError("Entrada instável antes da troca de HDMI.") from error
    port = _ports(await shell(HDMI_COMMAND)).get(target)
    if port is None or port[1] == _PORT_STATES[2]:
        raise ValueError("O Android não confirmou uma porta HDMI única.")
    raw, _ = port
    if probe.input_map and probe.input_map.get(raw.rsplit("/", 1)[-1]) != target:
        raise ValueError("O mapa de entradas não confirma a porta HDMI solicitada.")
    uri = "content://android.media.tv/passthrough/" + quote(raw, safe="")
    response = await shell(
        "am start --user current -a android.intent.action.VIEW "
        "-n com.tcl.tv/com.tcl.player.TVActivity -t vnd.android.cursor.item/channel "
        f"-d '{uri}' && echo TCL_HDMI_REQUESTED"
    )
    if not response.strip().endswith("TCL_HDMI_REQUESTED") or re.search(
        r"Error:|Exception|Permission Denial", response
    ):
        raise ValueError("O Android não confirmou a solicitação de troca de HDMI.")
    # The TV can report a temporary input or a CEC alias while switching.
    # Retry the observation, never the launch.
    for delay in (0.5, 1.0, 1.5):
        await asyncio.sleep(delay)
        try:
            if (await probe.observe_source()).source == target:
                return target
        except ContextError:
            continue
    raise ValueError("A TV não confirmou a entrada solicitada após a troca de HDMI.")


async def set_cec(shell: Shell, key: str, value: bool) -> bool:
    """Change one permitted CEC power preference and require an independent readback."""
    if not isinstance(key, str) or key not in _CEC_WRITABLE or type(value) is not bool:
        raise ValueError("Ajuste HDMI-CEC inválido.")
    flags = parse_hdmi(await shell(_CEC_COMMAND))
    if flags["cec_enabled"] is not True or flags[key] is None:
        raise ValueError("HDMI-CEC desativado ou ajuste indisponível neste firmware.")
    setting = _CEC_WRITABLE[key]
    get = f"cmd hdmi_control cec_setting get {setting}"
    if (await shell(get)).strip() != f"{setting} = {int(flags[key])}":
        raise ValueError("O estado HDMI-CEC mudou ou não foi confirmado.")
    if flags[key] is value:
        return value
    # AOSP echoes the requested setting. A silent successful setter must also
    # return a non-empty response through HA. Neither is a substitute for get.
    result = await shell(f"cmd hdmi_control cec_setting set {setting} {int(value)} && echo TCL_CEC_OK")
    expected = f"{setting} = {int(value)}"
    if result.strip().splitlines() not in (["TCL_CEC_OK"], [expected, "TCL_CEC_OK"]):
        raise ValueError("O Android não confirmou o comando HDMI-CEC.")
    if (await shell(get)).strip() != expected:
        raise ValueError("O Android não confirmou o ajuste HDMI-CEC após o envio.")
    return value
