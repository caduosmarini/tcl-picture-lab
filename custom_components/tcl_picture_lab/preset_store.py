"""JSON-safe preset collection keyed by name and exact video context."""

from __future__ import annotations

from collections.abc import Mapping

from .context import Preset, VideoContext

SCHEMA_VERSION = 1


class PresetCollection:
    """Presets for different inputs, signals, modes and apps never collide."""

    def __init__(self):
        self._presets: dict[tuple[str, VideoContext], Preset] = {}

    def put(self, preset: Preset, *, replace: bool = False) -> None:
        if not isinstance(preset, Preset):
            raise TypeError("Expected a Preset")
        key = preset.name, preset.context
        if key in self._presets and not replace:
            raise ValueError(f"Preset already exists for this name and context: {preset.name}")
        self._presets[key] = preset

    def get(self, name: str, context: VideoContext) -> Preset:
        return self._presets[name, context]

    def remove(self, name: str, context: VideoContext) -> Preset:
        return self._presets.pop((name, context))

    def names(self, context: VideoContext) -> tuple[str, ...]:
        return tuple(sorted(name for name, candidate in self._presets if candidate == context))

    @staticmethod
    def _sort_key(preset: Preset):
        context = preset.context
        return (context.source, context.signal, context.picture_mode, context.app or "", preset.name)

    def to_data(self) -> dict:
        return {
            "version": SCHEMA_VERSION,
            "presets": [
                {
                    "name": preset.name,
                    "context": {
                        "source": preset.context.source,
                        "signal": preset.context.signal,
                        "picture_mode": preset.context.picture_mode,
                        "app": preset.context.app,
                    },
                    "values": dict(preset.values),
                }
                for preset in sorted(self._presets.values(), key=self._sort_key)
            ],
        }

    @classmethod
    def from_data(cls, data: Mapping) -> PresetCollection:
        if not isinstance(data, Mapping) or set(data) != {"version", "presets"}:
            raise ValueError("Invalid preset collection")
        if type(data["version"]) is not int or data["version"] != SCHEMA_VERSION:
            raise ValueError("Unsupported preset schema version")
        if not isinstance(data["presets"], list):
            raise ValueError("Preset collection must contain a list")
        collection = cls()
        for item in data["presets"]:
            if not isinstance(item, Mapping) or set(item) != {"name", "context", "values"}:
                raise ValueError("Invalid preset item")
            context = item["context"]
            if not isinstance(context, Mapping) or set(context) != {"source", "signal", "picture_mode", "app"}:
                raise ValueError("Invalid stored video context")
            if not isinstance(item["values"], Mapping):
                raise ValueError("Preset values must be a mapping")
            collection.put(Preset(item["name"], VideoContext(**context), item["values"]))
        return collection
