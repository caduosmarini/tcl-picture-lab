"""Batch optional hardware observations, never ambiguous or partial frames."""

from .ambient import LIGHT_COMMAND, parse_light
from .audio import AUDIO_COMMAND, parse_audio
from .connection import NETWORK_COMMAND, parse_network
from .hdmi import HDMI_COMMAND, parse_hdmi, selectable_ports
from .picture_extras import FOCUS
from .source_probe import INPUT_PROPERTY, POWER_COMMAND, screen_is_on

EXTRA_COMMAND = (
    f"echo TCL_HDMI; {HDMI_COMMAND}; echo TCL_AUDIO; {AUDIO_COMMAND}; "
    f"echo TCL_LIGHT; {LIGHT_COMMAND}; echo TCL_NETWORK; {NETWORK_COMMAND}; "
    f'echo "panelFocus=$({FOCUS})"; echo TCL_END'
)

# A sound change can also affect HDMI-CEC. Refresh both without polling all
# picture settings, the firmware and the sleep timer again. Keep the two input
# samples and the panel state in this same, read-only ADB round trip.
AUDIO_REFRESH = (
    f"{INPUT_PROPERTY}; {EXTRA_COMMAND}; echo __PANEL__; {POWER_COMMAND}; {INPUT_PROPERTY}"
)


def confirmed_audio_extras(response, input_map, expected):
    """Return a complete frame only for the same input and an awake panel."""
    if response.count("\n__PANEL__\n") != 1:
        raise ValueError("Resposta incompleta após a troca de áudio.")
    before, after = response.split("\n__PANEL__\n")
    raw, _, frame = before.partition("\n")
    power, _, final = after.rpartition("\n")
    if (not raw or raw != final or raw != (expected.input.raw_input or "unknown")
            or not screen_is_on(power)):
        raise ValueError("A entrada ou a energia mudou após a troca de áudio.")
    return parse_extras(frame, input_map)


def parse_extras(response: str, input_map: dict | None = None) -> dict:
    lines = response.strip().splitlines()
    markers = ["TCL_HDMI", "TCL_AUDIO", "TCL_LIGHT", "TCL_NETWORK", "TCL_END"]
    if ([line for line in lines if line.startswith("TCL_")] != markers
            or lines[0] != markers[0] or lines[-1] != markers[-1]):
        raise ValueError("Resposta incompleta dos recursos adicionais.")
    start, audio, light, network, end = (lines.index(marker) for marker in markers)
    ports = "\n".join(lines[start + 1:audio])
    focus = [line for line in lines[network + 1:end] if line.startswith("panelFocus=")]
    return {
        "hdmi_in_focus": focus == ["panelFocus=player"],
        **parse_hdmi(ports),
        "selectable_ports": selectable_ports(ports, input_map or {}),
        **parse_audio("\n".join(lines[audio + 1:light])),
        **parse_light("\n".join(lines[light + 1:network])),
        "network": parse_network(lines[network + 1:end]),
    }
