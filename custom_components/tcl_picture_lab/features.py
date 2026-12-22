"""Batch optional hardware observations, never ambiguous or partial frames."""

from .ambient import LIGHT_COMMAND, parse_light
from .audio import AUDIO_COMMAND, parse_audio
from .hdmi import HDMI_COMMAND, parse_hdmi, selectable_ports

EXTRA_COMMAND = (
    f"echo TCL_HDMI; {HDMI_COMMAND}; echo TCL_AUDIO; {AUDIO_COMMAND}; "
    f"echo TCL_LIGHT; {LIGHT_COMMAND}; echo TCL_END"
)


def parse_extras(response: str, input_map: dict | None = None) -> dict:
    lines = response.strip().splitlines()
    markers = ["TCL_HDMI", "TCL_AUDIO", "TCL_LIGHT", "TCL_END"]
    if ([line for line in lines if line.startswith("TCL_")] != markers
            or lines[0] != markers[0] or lines[-1] != markers[-1]):
        raise ValueError("Resposta incompleta dos recursos adicionais.")
    start, audio, light, end = (lines.index(marker) for marker in markers)
    ports = "\n".join(lines[start + 1:audio])
    return {
        **parse_hdmi(ports),
        "selectable_ports": selectable_ports(ports, input_map or {}),
        **parse_audio("\n".join(lines[audio + 1:light])),
        **parse_light("\n".join(lines[light + 1:end])),
    }
