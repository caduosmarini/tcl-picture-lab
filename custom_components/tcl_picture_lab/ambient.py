"""Read TCL's internal light sensor and propose guarded SDR backlight changes."""

from __future__ import annotations

import re
from collections.abc import Mapping

from .context import VideoContext
from .source_probe import ambient_backlight

_SENSOR = "Light Sensor GT4315_DALS_Z1"
_MAX_AGE = 5.0
_SATURATION = 255

# Stop at the first non-event after this sensor's header. Keep the dump and
# other sensors on the TV, and sample elapsed time on that same device.
LIGHT_COMMAND = (
    "r=$(dumpsys sensorservice | sed -nE "
    f"-e '/^[[:space:]]*{_SENSOR}: last /{{p' -e ':more' -e 'n' "
    r"-e '/^[[:space:]]*[0-9]+ \(ts=/{p' -e 'b more' -e '}' -e '}' "
    f"-e '/^[[:space:]]*{_SENSOR}[[:space:]]+0x[[:xdigit:]]+ *[|] *status:/p'); "
    r"""printf '%s\n' "$r" | grep -F 'Light Sensor'; """
    r"""printf '%s\n' "$r" | grep -F '(ts=' | tail -n 2; """
    "cat /proc/uptime"
)

_HEADER = re.compile(rf"{_SENSOR}: last ([1-9][0-9]?) events?")
_ACTIVE = re.compile(rf"{_SENSOR}\s+0x[0-9A-Fa-f]+\s*\|\s*status:\s*active\s*\|\s*pending flush events 0")
_DECIMAL = r"[0-9]{1,12}(?:\.[0-9]{1,12})?"
_UPTIME = re.compile(rf"({_DECIMAL})\s+{_DECIMAL}")
_EVENT = re.compile(
    rf"([1-9][0-9]?)\s+\(ts=({_DECIMAL}),\s*wall=[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}\.[0-9]+\)"
    rf"\s+({_DECIMAL}),\s*-?{_DECIMAL},\s*-?{_DECIMAL},?"
)


def parse_light(text: str) -> dict:
    """Accept only unambiguous, fresh events. Never infer lux from channel two."""
    unavailable = {"lux": None, "light_status": "unavailable"}
    if not isinstance(text, str):
        return unavailable
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) not in (4, 5):
        return unavailable
    headers = [match for line in lines if (match := _HEADER.fullmatch(line))]
    uptime = _UPTIME.fullmatch(lines[-1])
    if len(headers) != 1 or not uptime or sum(bool(_ACTIVE.fullmatch(line)) for line in lines) != 1:
        return unavailable
    count = int(headers[0][1])
    events = [match for line in lines if (match := _EVENT.fullmatch(line))]
    if len(events) != min(2, count) or len(lines) != len(events) + 3:
        return unavailable
    if [int(event[1]) for event in events] != list(range(max(1, count - 1), count + 1)):
        return unavailable
    if len(events) == 2 and float(events[0][2]) >= float(events[1][2]):
        return unavailable
    age = float(uptime[1]) - float(events[-1][2])
    if age < -0.01:  # /proc/uptime truncates elapsed time to hundredths.
        return unavailable
    if age > _MAX_AGE:
        return {"lux": None, "light_status": "stale"}
    lux = float(events[-1][3])
    if lux >= _SATURATION:
        return {"lux": None, "light_status": "saturated"}
    return {"lux": lux, "light_status": "ok"}


class AmbientBacklight:
    """Propose a change only after two consistent observations outside the deadband."""

    def __init__(self, *, dark_lux=5, bright_lux=300, low=15, high=80, min_change=5):
        self._curve = dict(dark_lux=dark_lux, bright_lux=bright_lux, low=low, high=high)
        ambient_backlight(0, **self._curve)
        if type(min_change) is not int or not 1 <= min_change <= 100:
            raise ValueError("A variação mínima precisa ser um inteiro entre 1 e 100.")
        self._min_change = min_change
        self.reset()

    def reset(self) -> None:
        self._pending = None

    def target(
        self,
        context: VideoContext | None,
        light: Mapping | None,
        current: int | None,
        *,
        enabled: bool = False,
    ) -> int | None:
        """Evaluate one polling cycle without performing any writes."""
        previous = self._pending
        self.reset()
        if (
            enabled is not True
            or not isinstance(context, VideoContext)
            or not context.known
            or context.signal != "sdr"
            or type(current) is not int
            or not 0 <= current <= 100
            or not isinstance(light, Mapping)
            or light.get("light_status") != "ok"
        ):
            return None
        lux = light.get("lux")
        if type(lux) not in (int, float) or not 0 <= lux < _SATURATION:
            return None
        target = ambient_backlight(lux, **self._curve)
        if abs(target - current) < self._min_change:
            return None
        candidate = (context, current, target > current)
        if candidate == previous:
            return target
        self._pending = candidate
        return None
