"""Read the TCL output preference, effective media route and raw sound settings."""

import re

TV = "Alto-falantes da TV"
ARC = "ARC/eARC"
OUTPUT_SETTING = "tcl_device_out_type"
_FIELDS = {
    "sound_mode": "sound_mode", "balance": "balance", "night_mode": "night_mode",
    "atmos": "atmos", "spdif_delay": "spdif_delay",
    **{f"eq{i}": f"eq_band_{i}" for i in range(7)},
}
ROUTE_COMMAND = (
    "dumpsys audio | sed -n '/^- STREAM_MUSIC:$/,/^- STREAM_/{ /^ *Devices:/p; }'"
    " | sed -E '/^ *Devices: (speaker|hdmi_arc|hdmi_earc)(\\([0-9a-fA-F]+\\))? *$/!s/.*/other/'"
)
AUDIO_COMMAND = (
    ROUTE_COMMAND + f'; out=$(settings get global {OUTPUT_SETTING}); '
    f'case "$out" in 2|16) echo "{OUTPUT_SETTING}=$out" ;; esac; '
    "settings --user current list system | grep -E "
    "'^tcl_sys_audio_(" + "|".join(_FIELDS.values()) + ")=-?[0-9]{1,6}$'"
)


def parse_route(text: str) -> str | None:
    """A CEC acknowledgement or an eARC link alone does not establish routing."""
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if len(rows) != 1:
        return None
    if re.fullmatch(r"Devices: speaker(?:\(2\))?", rows[0]):
        return TV
    if re.fullmatch(r"Devices: (?:hdmi_arc(?:\(40000\))?|hdmi_earc(?:\(40001\))?)", rows[0]):
        return ARC
    return None


def parse_audio(text: str) -> dict:
    lines = text.splitlines()
    prefix = OUTPUT_SETTING + "="
    route = "\n".join(line for line in lines if not line.startswith(("tcl_sys_audio_", prefix)))
    result = {"audio_route": parse_route(route)}
    modes = [line.removeprefix(prefix) for line in lines if line.startswith(prefix)]
    if len(modes) == 1 and modes[0] in ("2", "16"):
        result["audio_output_mode"] = int(modes[0])
    for name, field in _FIELDS.items():
        numbers = re.findall(rf"^tcl_sys_audio_{field}=(-?[0-9]{{1,6}})$", text, re.MULTILINE)
        if len(numbers) == 1:
            result[name] = int(numbers[0])
    return result
