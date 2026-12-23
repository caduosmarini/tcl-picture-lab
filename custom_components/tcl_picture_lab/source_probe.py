"""Typed input observations and ambient control for the HTTP panel."""

from dataclasses import dataclass

from .context import SIGNALS, VideoContext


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
