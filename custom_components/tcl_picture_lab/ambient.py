"""Propose guarded SDR backlight changes."""

from __future__ import annotations

from collections.abc import Mapping

from .context import VideoContext
from .source_probe import ambient_backlight

_SATURATION = 255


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
