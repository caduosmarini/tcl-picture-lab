"""Observe the active input using the documented TCL property and a signal provider."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .context import ContextError, SOURCES, SIGNALS, VideoContext

INPUT_PROPERTY = "getprop sys.tcl.inputid unknown"
APP_COMMAND = "dumpsys window displays | grep 'mCurrentFocus=' || echo unknown"
# Android creates extra controllers for virtual displays. Keep only the logical
# ID and type, never the display name, owner or device identifier. A controller
# repeats mDisplayId in several subsections, so use its own header for binding.
POWER_COMMAND = (
    "dumpsys power | grep -E '^[[:space:]]*mWakefulness(Changing)?=[A-Za-z]+[[:space:]]*$'; "
    "(dumpsys display && echo TCL_DISPLAY_END) | sed -nE "
    "'s/^[[:space:]]+//; s/[[:space:]]+$//; "
    "/^(Logical Displays: size=[0-9]+|Display Power Controllers: size=[0-9]+|TCL_DISPLAY_END)$/p; "
    "/^Display [0-9]+:$/,/^mBaseDisplayInfo=/ { "
    "/^(Display [0-9]+:|mDisplayId=[0-9]+|mIsEnabled=(true|false))$/p; "
    r"s/^mBaseDisplayInfo=DisplayInfo\{.*displayId ([0-9]+),.*type ([A-Z]+).*$/base=\1 \2/p; }; "
    "/^Display Power Controller:$/,/^Display Power Controller Locked State:$/ { "
    "/^(Display Power Controller:|mDisplayId=[0-9]+)$/p; }; "
    "/^(Display Power State:|mScreenState=[A-Z_]+|mScreenReady=(true|false))$/p'"
)
HDMI_COMMAND = (
    INPUT_PROPERTY + "; "
    r"dumpsys tv_input | grep -E '^[[:space:]]*(TvInputHardwareInfo .*hdmi_port=|"
    r"[0-9]+: com\.tcl\.tvinput/\.TvPassThroughService/(HDMI|HW))'; "
    "dumpsys hdmi_control | grep -E '^[[:space:]]*(port_id:|mActiveSource:)'; "
    + INPUT_PROPERTY
)
TCL_HDMI = re.compile(r"com\.tcl\.tvinput/\.TvPassThroughService/(HW\d+|HDMI[0-9A-Fa-f]{6})")
CHANNEL_PLUS = "com.tcl.channelplus/com.tcl.iptv.service.InputService"
# Redact unrelated sessions and windows on the TV. Multiple results fail closed.
CHANNEL_PLUS_CHECK = (
    r"dumpsys tv_input | grep -E '^[[:space:]]*inputId: ' | sed -E 's/^[[:space:]]*inputId: //; /^com\.tcl\.channelplus\/com\.tcl\.iptv\.service\.InputService$/!s/.*/other/'; "
    r"dumpsys window displays | grep 'mCurrentFocus=' | sed -E '/[[:space:]]com\.tcl\.tv\/com\.tcl\.tv\.TVActivity\}$/!s/.*/other/; /TVActivity/s/.*/tv-focus/'; "
    + INPUT_PROPERTY
)


def screen_is_on(response: str) -> bool:
    """Require a complete display map and an enabled, ready internal panel 0."""
    lines = [line.strip() for line in response.splitlines() if line.strip()]
    if (lines[:2] != ["mWakefulness=Awake", "mWakefulnessChanging=false"]
            or lines[-1] != "TCL_DISPLAY_END"):
        return False
    count = re.fullmatch(r"Logical Displays: size=([1-9][0-9]?)", lines[2])
    if not count:
        return False
    size = int(count[1])
    # Each logical display has four rows, each power controller has five.
    split = 3 + 4 * size
    if len(lines) != 5 + 9 * size or lines[split] != f"Display Power Controllers: size={size}":
        return False

    displays = set()
    for pos in range(3, split, 4):
        match = re.fullmatch(
            r"Display (0|[1-9][0-9]*):\nmDisplayId=\1\nmIsEnabled=(true|false)\n"
            r"base=\1 (INTERNAL|VIRTUAL|EXTERNAL|WIFI|OVERLAY)",
            "\n".join(lines[pos:pos + 4]),
        )
        if not match or match[1] in displays:
            return False
        display_id, enabled, kind = match.groups()
        if (display_id == "0") != (kind == "INTERNAL") or (display_id == "0" and enabled != "true"):
            return False
        displays.add(display_id)

    if "0" not in displays:
        return False
    for pos in range(split + 1, len(lines) - 1, 5):
        match = re.fullmatch(
            r"Display Power Controller:\nmDisplayId=([0-9]+)\nDisplay Power State:\n"
            r"mScreenState=([A-Z_]+)\nmScreenReady=(true|false)",
            "\n".join(lines[pos:pos + 5]),
        )
        if not match or match[1] not in displays:
            return False
        display_id, state, ready = match.groups()
        if display_id == "0" and (state != "ON" or ready != "true"):
            return False
        displays.remove(display_id)
    return not displays


def hdmi_source(raw: str, response: str) -> str:
    """Correlate a TCL input with Android's hardware or active CEC port."""
    lines = [line.strip() for line in response.splitlines() if line.strip()]
    if not lines or lines[-1] != raw:
        raise ContextError("A entrada mudou durante a identificação da porta HDMI.")
    ids = [line.split(": ", 1)[0] for line in lines if line.endswith(": " + raw)]
    if len(ids) != 1 or not ids[0].isdecimal():
        return "unknown"
    input_id = int(ids[0])
    suffix = raw.rsplit("/", 1)[-1]
    if suffix == f"HW{input_id}":
        ports = re.findall(
            rf"TvInputHardwareInfo \{{id={input_id}, type=9, [^}}\n]*hdmi_port=([1-4]),", response
        )
    else:
        active = re.findall(r"mActiveSource: \(0x([\da-fA-F]+), 0x([\da-fA-F]{4})\)", response)
        if len(active) != 1:
            return "unknown"
        logical, physical = (int(value, 16) for value in active[0])
        if logical != input_id or suffix.upper() != f"HDMI{physical:04X}{logical:02X}":
            return "unknown"
        ports = re.findall(
            rf"port_id: ([1-4]), type: \w+, address: 0x{physical:04x},", response, re.IGNORECASE
        )
    return f"HDMI{ports[0]}" if len(ports) == 1 else "unknown"


def parse_input_map(raw: str) -> dict[str, str]:
    """Explicit mapping from verified input suffixes to physical inputs."""
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as error:
        raise ValueError("Use um objeto JSON com as entradas confirmadas.") from error
    if not isinstance(value, dict):
        raise ValueError("O mapa precisa ser um objeto JSON.")
    result = {}
    for source, identifiers in value.items():
        if source not in SOURCES - {"unknown"} or not isinstance(identifiers, list) or not identifiers:
            raise ValueError("Entrada ou lista de identificadores inválida.")
        for identifier in identifiers:
            if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]+", identifier):
                raise ValueError("O identificador deve ser o sufixo confirmado, sem barras.")
            if identifier in result:
                raise ValueError("Um identificador não pode pertencer a duas entradas.")
            result[identifier] = source
    return result


def input_identifier(value: str) -> str | None:
    value = value.strip()
    if not value or value.lower() in {"null", "none", "unknown", "undefined"}:
        return None
    # TCL returns a flattened service/input ID or a simple input ID. Reject other shell output.
    if not re.fullmatch(r"[A-Za-z0-9_.:/-]+", value):
        return None
    return value


def foreground_app(value: str) -> str | None:
    focused = [line for line in value.splitlines() if "mCurrentFocus=" in line]
    if len(focused) != 1:
        return None
    match = re.search(r"\b([A-Za-z][A-Za-z0-9_.]+)/(?:\.?[A-Za-z0-9_.$]+)\b", focused[0])
    return match.group(1) if match else None


def normalize_signal(value: str | None) -> str:
    if not isinstance(value, str):
        return "unknown"
    normalized = value.strip().lower().replace(" ", "_").replace("-", "_")
    normalized = {"hdr10+": "hdr10plus", "hdr10_plus": "hdr10plus", "dolbyvision": "dolby_vision"}.get(normalized, normalized)
    return normalized if normalized in SIGNALS else "unknown"


@dataclass(frozen=True)
class SourceObservation:
    raw_input: str | None
    source: str
    signal: str
    app: str | None = None


@dataclass(frozen=True)
class PictureObservation:
    input: SourceObservation
    picture_mode: int | None

    @property
    def video_context(self) -> VideoContext:
        return VideoContext(self.input.source, self.input.signal, self.picture_mode, self.input.app)

    @property
    def current_identified(self) -> bool:
        return bool(self.input.raw_input and self.input.source != "unknown" and self.picture_mode is not None
                    and (self.input.source != "apps" or self.input.app))


class SourceProbe:
    """A current-input property is evidence; a list of available HDMI ports is not."""

    def __init__(self, shell, input_map, signal_provider):
        self.shell = shell
        self.input_map = dict(input_map)
        self.signal_provider = signal_provider

    async def screen_on(self) -> bool:
        return screen_is_on(await self.shell(POWER_COMMAND))

    async def observe_source(self) -> SourceObservation:
        if self.input_map:
            raw = input_identifier(await self.shell(INPUT_PROPERTY))
            source = self.input_map.get(raw.rsplit("/", 1)[-1], "unknown") if raw else "unknown"
        else:
            # Bracket the hardware/CEC dump with two independent input reads
            # in one ADB round trip. A truncated dump never confirms a port.
            first, _, ports = (await self.shell(HDMI_COMMAND)).strip().partition("\n")
            raw = input_identifier(first)
            if not ports or ports.splitlines()[-1].strip() != first.strip():
                raise ContextError("A entrada mudou durante a identificação da porta HDMI.")
            source = hdmi_source(raw, ports) if raw and TCL_HDMI.fullmatch(raw) else "unknown"
            if raw == CHANNEL_PLUS:
                evidence = (await self.shell(CHANNEL_PLUS_CHECK)).strip().splitlines()
                if not evidence or evidence[-1] != raw:
                    raise ContextError("A entrada mudou durante a verificação da TV ao vivo.")
                if evidence == [raw, "tv-focus", raw]:
                    source = "tv"
        app = foreground_app(await self.shell(APP_COMMAND)) if source == "apps" else None
        signal = normalize_signal(await self.signal_provider(source, raw))
        return SourceObservation(raw, source, signal, app)

    async def observe(self, picture_mode_reader) -> PictureObservation:
        before = await self.observe_source()
        mode = await picture_mode_reader()
        after = await self.observe_source()
        if before != after:
            raise ContextError("A entrada ou o sinal mudou durante a leitura do modo de imagem.")
        return PictureObservation(after, mode)


def ambient_backlight(lux, *, dark_lux=5, bright_lux=300, low=15, high=80) -> int:
    """Interpolate a user-selected SDR curve; validates input and clamps endpoints."""
    import math

    values = (lux, dark_lux, bright_lux, low, high)
    if any(type(value) not in (float, int) or not math.isfinite(value) for value in values):
        raise ValueError("A curva precisa conter números finitos.")
    if not 0 <= dark_lux < bright_lux or not 0 <= low <= high <= 100 or lux < 0:
        raise ValueError("Limites de luminosidade ou brilho inválidos.")
    fraction = max(0.0, min(1.0, (lux - dark_lux) / (bright_lux - dark_lux)))
    return round(low + fraction * (high - low))
