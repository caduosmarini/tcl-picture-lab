"""Read ranges and write permissions for the HTTP picture controls."""

from dataclasses import dataclass
from types import MappingProxyType


class DisplayError(Exception):
    """The TV response failed validation."""


@dataclass(frozen=True)
class Setting:
    minimum: int
    maximum: int
    writable: bool = False


SETTINGS = MappingProxyType({
    "backlight": Setting(0, 100, writable=True),
    "contrast": Setting(0, 100, writable=True),
    "dynamic_contrast": Setting(0, 2, writable=True),
    "color_space": Setting(0, 3, writable=True),
    "black_level": Setting(0, 100),
    "hue": Setting(0, 100),
    "saturation": Setting(0, 100),
    "color_temperature": Setting(0, 4),
    "picture_mode": Setting(0, 60),
    "blue_light_filter": Setting(0, 1),
})
