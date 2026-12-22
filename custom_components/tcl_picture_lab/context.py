"""Capture and apply picture presets for a verified active video context."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType


SOURCES = frozenset({"HDMI1", "HDMI2", "HDMI3", "HDMI4", "apps", "tv", "unknown"})
SIGNALS = frozenset({"sdr", "hdr10", "hdr10plus", "dolby_vision", "hlg", "unknown"})


class ContextError(Exception):
    """The video context is missing, incomplete, or changed during an operation."""


@dataclass(frozen=True)
class VideoContext:
    source: str
    signal: str
    picture_mode: int | None
    app: str | None = None

    def __post_init__(self):
        if not isinstance(self.source, str) or not isinstance(self.signal, str) or self.source not in SOURCES or self.signal not in SIGNALS:
            raise ValueError("Unrecognized video source or signal")
        if self.picture_mode is not None and (type(self.picture_mode) is not int or self.picture_mode < 0):
            raise ValueError("Picture mode must be a nonnegative integer")
        if self.app is not None and (not isinstance(self.app, str) or not self.app.strip()):
            raise ValueError("Invalid application identifier")
        if self.source != "apps" and self.app is not None:
            raise ValueError("An app identifier belongs only to the apps source")

    @property
    def known(self) -> bool:
        return (
            self.source != "unknown"
            and self.signal != "unknown"
            and self.picture_mode is not None
            and (self.source != "apps" or self.app is not None)
        )


@dataclass(frozen=True)
class Preset:
    name: str
    context: VideoContext
    values: Mapping[str, int]

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("A preset needs a nonempty name")
        if not isinstance(self.context, VideoContext) or not self.context.known:
            raise ContextError("A preset needs a fully identified video context")
        if not isinstance(self.values, Mapping) or not self.values:
            raise ValueError("A preset needs at least one picture adjustment")
        for setting, value in self.values.items():
            if not isinstance(setting, str) or not setting.strip() or type(value) is not int:
                raise ValueError("Each picture adjustment needs a name and an integer value")
            if setting == "picture_mode":
                raise ValueError("A preset cannot change the picture mode that defines its context")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


@dataclass(frozen=True)
class ApplyResult:
    status: str
    applied: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    failed_setting: str | None = None
    uncertain_setting: str | None = None
    detail: str | None = None
    initial_context: VideoContext | None = None
    final_context: VideoContext | None = None

    @property
    def successful(self) -> bool:
        return self.status == "applied"


class PresetController:
    """Serialize operations and stop at any unverified input/signal/mode transition.

    No source or picture mode switching is performed. Confirmed writes are not
    rolled back automatically: even a rollback can target a different input.
    The reported uncertain setting may have changed before a failure occurred.
    """

    def __init__(
        self,
        get_context: Callable[[], Awaitable[VideoContext]],
        read_setting: Callable[[str], Awaitable[int]],
        write_setting: Callable[[str, int], Awaitable[int]],
        validate_setting: Callable[[str, int], None] | None = None,
    ):
        self.get_context = get_context
        self.read_setting = read_setting
        self.write_setting = write_setting
        self.validate_setting = validate_setting
        self._lock = asyncio.Lock()

    @staticmethod
    def _require_context(expected: VideoContext, actual: VideoContext) -> None:
        if not actual.known:
            raise ContextError("The active video context could not be fully identified")
        if actual != expected:
            raise ContextError(f"Active video context changed from {expected} to {actual}")

    async def capture(self, name: str, settings: Sequence[str]) -> Preset:
        async with self._lock:
            initial = await self.get_context()
            self._require_context(initial, initial)
            values = {}
            for setting in dict.fromkeys(settings):
                self._require_context(initial, await self.get_context())
                value = await self.read_setting(setting)
                self._require_context(initial, await self.get_context())
                if self.validate_setting is not None:
                    self.validate_setting(setting, value)
                values[setting] = value
            return Preset(name, initial, values)

    async def apply(self, preset: Preset) -> ApplyResult:
        async with self._lock:
            applied: list[str] = []
            unchanged: list[str] = []
            initial = None
            final = None
            current = None
            in_flight = False
            try:
                initial = final = await self.get_context()
                self._require_context(preset.context, initial)
                # Validate the whole preset before the first possible write.
                if self.validate_setting is not None:
                    for current, value in preset.values.items():
                        self.validate_setting(current, value)
                for current, value in preset.values.items():
                    final = await self.get_context()
                    self._require_context(preset.context, final)
                    before = await self.read_setting(current)
                    final = await self.get_context()
                    self._require_context(preset.context, final)
                    if before == value:
                        unchanged.append(current)
                        continue
                    in_flight = True
                    returned = await self.write_setting(current, value)
                    final = await self.get_context()
                    self._require_context(preset.context, final)
                    actual = await self.read_setting(current)
                    final = await self.get_context()
                    self._require_context(preset.context, final)
                    if returned != value or actual != value:
                        raise RuntimeError(f"Readback mismatch for {current}: expected {value}, returned {returned}, read {actual}")
                    applied.append(current)
                    in_flight = False
            except ContextError as error:
                return ApplyResult("context_changed", tuple(applied), tuple(unchanged), current,
                                   current if in_flight else None, str(error), initial, final)
            except Exception as error:
                # A timeout or rejected command may nevertheless have modified the TV.
                # Rechecking the context is read-only and can clarify the partial outcome.
                if in_flight:
                    try:
                        final = await self.get_context()
                        self._require_context(preset.context, final)
                    except ContextError as context_error:
                        return ApplyResult("context_changed", tuple(applied), tuple(unchanged), current,
                                           current, f"{error}; {context_error}", initial, final)
                    except Exception:
                        final = None
                return ApplyResult("failed", tuple(applied), tuple(unchanged), current,
                                   current if in_flight else None, str(error), initial, final)
            return ApplyResult("applied", tuple(applied), tuple(unchanged), initial_context=initial, final_context=final)
