"""TCL display Binder adapter, guarded by an audited JAR SHA-256.

The reference profile describes the G08/MT9653 Android 14 model documented
by JJGantt/google-tv, not an assertion of compatibility with firmware V632.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Awaitable, Callable, Mapping

from custom_components.tcl_picture_lab.protocol import DisplayError, SETTINGS as PANEL_SETTINGS

Shell = Callable[[str], Awaitable[str]]
DISPLAY_JAR = "/system_ext/framework/com.tcl.tv.display.jar"


class UnsupportedFirmware(DisplayError):
    """No audited profile matches the supplied firmware identity."""


@dataclass(frozen=True)
class Setting:
    minimum: int
    maximum: int
    getter: int
    getter_args: tuple[int, ...] = ()
    setter: int | None = None
    setter_prefix: tuple[int, ...] = ()
    setter_suffix: tuple[int, ...] = ()

    @property
    def writable(self) -> bool:
        return self.setter is not None


def _setting(key, *args, **kwargs):
    spec = PANEL_SETTINGS[key]
    setting = Setting(spec.minimum, spec.maximum, *args, **kwargs)
    if setting.writable != spec.writable:
        raise ValueError("Legacy permissions differ from HTTP settings")
    return setting


SETTINGS = MappingProxyType({
    # UI Brightness means backlight; UI Black Level is the vendor's Brightness.
    # Apply mode 0 targets the current picture mode. Act 2 applies and saves.
    "backlight": _setting("backlight", 101, setter=100, setter_prefix=(0,), setter_suffix=(2,)),
    "contrast": _setting("contrast", 32, (0,), 31, (0, 0), (2,)),
    "dynamic_contrast": _setting("dynamic_contrast", 48, (0,), 47, (0, 0), (2,)),
    "color_space": _setting("color_space", 73, (0,), 72, (0, 0), (2,)),
    "black_level": _setting("black_level", 30, (0,)),
    "hue": _setting("hue", 34, (0,)),
    "saturation": _setting("saturation", 38, (0,)),
    "color_temperature": _setting("color_temperature", 54, (0,)),
    "picture_mode": _setting("picture_mode", 27),
    "blue_light_filter": _setting("blue_light_filter", 109, (0,)),
})


@dataclass(frozen=True)
class DisplayProfile:
    """Verified firmware identity and transaction signatures.

    An alternate profile requires an independently audited mapping. A newly
    observed SHA by itself does not establish transaction compatibility.
    """
    jar_sha256: str
    settings: Mapping[str, Setting]
    device: str = "G08"
    android_version: str = "14"
    firmware: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", self.jar_sha256):
            raise ValueError("Expected a lowercase hexadecimal SHA-256")
        if not self.device or not self.android_version:
            raise ValueError("Expected device and Android version")
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))


REFERENCE_PROFILE = DisplayProfile(
    "c14f5ea2d1374ab5a6abeae0c6bbfa15a6a0129a12aad7908332c62fc44a4600",
    SETTINGS,
)


def parse_parcel(response: str) -> int:
    """Decode scalar service-call response, requiring zero Binder status.

    Android prints Parcel inline or as an offset-labelled hexadecimal dump.
    Any exception, permission denial or unexpected shape fails closed.
    """
    match = re.fullmatch(r"\s*Result:\s*Parcel\((.*?)\)\s*", response, flags=re.DOTALL)
    if match is None:
        raise DisplayError("Expected a Binder Parcel response")
    scalar = re.fullmatch(
        r"(?:0x00000000:[ \t]*)?([0-9a-fA-F]{8}(?:[ \t]+[0-9a-fA-F]{8})+)"
        r"(?:[ \t]+'([\x20-\x7e]+)')?",
        match.group(1).strip(),
    )
    if scalar is None:
        raise DisplayError("Invalid scalar Binder Parcel")
    words = scalar.group(1).split()
    status, value = words[:2]
    if int(status, 16) != 0:
        raise DisplayError(f"Binder rejected operation with status {status}")
    # Binder prints the little-endian bytes literally, even an embedded quote.
    # A dump may also use dots for every byte and pad the last row with spaces.
    preview = scalar.group(2)
    if preview is not None:
        payload = b"".join(int(word, 16).to_bytes(4, "little") for word in words)
        expected = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in payload)
        masked = "." * len(payload)
        if preview not in (expected, expected.ljust(16), masked, masked.ljust(16)):
            raise DisplayError("Invalid Binder Parcel ASCII preview")
    return int(value, 16)


class PictureController:
    """Read/write verified picture settings using one supplied ADB shell."""

    def __init__(self, shell: Shell, profile: DisplayProfile = REFERENCE_PROFILE):
        self.shell = shell
        self.profile = profile
        self._lock = asyncio.Lock()

    async def identify(self) -> str:
        return self._parse_jar_hash(await self.shell(f"sha256sum {DISPLAY_JAR}"))

    @staticmethod
    def _parse_jar_hash(response: str) -> str:
        match = re.fullmatch(r"\s*([0-9a-fA-F]{64})\s+" + re.escape(DISPLAY_JAR) + r"\s*", response)
        if match is None:
            raise DisplayError("The display JAR SHA-256 could not be read")
        return match.group(1).lower()

    async def _read_batch(self, commands: list[str]) -> list[str]:
        """Frame each read, including empty and multiline results, in a single ADB call."""
        markers = [f"__TCL_{index}__" for index in range(len(commands) + 1)]
        steps = [f"echo {markers[0]}"]
        for command, marker in zip(commands, markers[1:], strict=True):
            steps.extend((command, f"echo {marker}"))

        response = await self.shell("; ".join(steps))
        lines = response.strip().splitlines()
        offsets = [i for i, line in enumerate(lines) if "__TCL_" in line]
        if (
            [lines[i] for i in offsets] != markers
            or offsets[0] != 0
            or offsets[-1] != len(lines) - 1
        ):
            raise DisplayError("Invalid or incomplete ADB batch")
        return [
            "\n".join(lines[start + 1:end]).strip()
            for start, end in zip(offsets, offsets[1:])
        ]

    async def firmware_info(self) -> dict[str, str]:
        properties = (
            ("device", "ro.product.device"),
            ("android_version", "ro.build.version.release"),
            ("firmware", "ro.software.version_id"),
            ("fingerprint", "ro.build.fingerprint"),
        )
        commands = [f"getprop {prop}" for _, prop in properties]
        commands.append(f"sha256sum {DISPLAY_JAR}")
        *values, jar_response = await self._read_batch(commands)
        result = {}
        for (key, prop), value in zip(properties, values, strict=True):
            if not value or "\n" in value or "\r" in value:
                raise DisplayError(f"Missing or invalid firmware property {prop}")
            result[key] = value
        result["jar_sha256"] = self._parse_jar_hash(jar_response)
        return result

    async def verify_firmware(self) -> str:
        info = await self.firmware_info()
        if (info["jar_sha256"] != self.profile.jar_sha256
                or info["device"] != self.profile.device
                or info["android_version"] != self.profile.android_version
                or (self.profile.firmware is not None and info["firmware"] != self.profile.firmware)):
            raise UnsupportedFirmware(
                f"Firmware identity has no audited profile: {info['firmware']}, "
                f"device {info['device']}, Android {info['android_version']}, "
                f"JAR SHA-256 {info['jar_sha256']}"
            )
        return info["firmware"]

    def _setting(self, name: str) -> Setting:
        try:
            return self.profile.settings[name]
        except KeyError as error:
            raise DisplayError(f"Unsupported setting: {name}") from error

    @staticmethod
    def _binder_command(code: int, args: tuple[int, ...]) -> str:
        command = f"service call tcl_tv_display {code}"
        for arg in args:
            command += f" i32 {arg}"
        return command

    @staticmethod
    def _parse_reading(setting: Setting, response: str) -> int:
        value = parse_parcel(response)
        if not setting.minimum <= value <= setting.maximum:
            raise DisplayError(f"Unexpected setting value: {value}")
        return value

    async def _read(self, setting: Setting) -> int:
        command = self._binder_command(setting.getter, setting.getter_args)
        return self._parse_reading(setting, await self.shell(command))

    async def read(self, setting: str) -> int:
        spec = self._setting(setting)
        async with self._lock:
            await self.verify_firmware()
            return await self._read(spec)

    async def read_all(self) -> dict[str, int]:
        """Collect supported scalar results, checking firmware once per batch."""
        _, values = await self.read_snapshot()
        return values

    async def read_snapshot(self) -> tuple[str, dict[str, int]]:
        """Keep the validated software revision with the readings it authorizes."""
        async with self._lock:
            # Verify in Python before sending any firmware-specific Binder code.
            firmware = await self.verify_firmware()
            settings = self.profile.settings
            if not settings:
                return firmware, {}
            reads = list(settings.values())
            mode_spec = settings.get("picture_mode")
            if mode_spec:
                reads = [mode_spec, *reads, mode_spec]
            commands = [self._binder_command(spec.getter, spec.getter_args) for spec in reads]
            responses = await self._read_batch(commands)
            readings = responses[1:-1] if mode_spec else responses
            values = {}
            for (name, spec), response in zip(settings.items(), readings, strict=True):
                try:
                    values[name] = self._parse_reading(spec, response)
                except DisplayError:
                    continue
            if mode_spec:
                initial_mode = self._parse_reading(mode_spec, responses[0])
                final_mode = self._parse_reading(mode_spec, responses[-1])
                if values.get("picture_mode") != initial_mode or final_mode != initial_mode:
                    raise DisplayError("Picture mode changed during snapshot")
            return firmware, values

    def validate_setting(self, setting: str, value: int) -> None:
        spec = self._setting(setting)
        if spec.setter is None:
            raise DisplayError(f"Setting is read-only: {setting}")
        if type(value) is not int or not spec.minimum <= value <= spec.maximum:
            raise DisplayError(f"Expected an integer between {spec.minimum} and {spec.maximum}")

    async def set(self, setting: str, value: int, *, expected_picture_mode=None, guard=None) -> int:
        self.validate_setting(setting, value)
        spec = self._setting(setting)
        async with self._lock:
            await self.verify_firmware()
            previous = await self._read(spec)
            if expected_picture_mode is not None:
                if await self._read(self._setting("picture_mode")) != expected_picture_mode:
                    raise DisplayError("Picture mode changed before adjustment")
            if guard is not None:
                await guard()
            if previous == value:
                return previous
            command = self._binder_command(spec.setter, spec.setter_prefix + (value,) + spec.setter_suffix)
            result = parse_parcel(await self.shell(command))
            if result != 1:
                raise DisplayError(f"TV rejected setting change: {result}")
            actual = await self._read(spec)
            if actual != value:
                raise DisplayError(f"TV reported {actual}, requested {value}")
            return actual
