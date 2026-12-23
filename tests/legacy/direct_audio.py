"""Direct, firmware-specific output selection with effective-route readback."""

import asyncio
from collections.abc import Awaitable, Callable
import re

from .audio import ARC, OUTPUT_SETTING, ROUTE_COMMAND, TV, parse_route
from custom_components.tcl_picture_lab.context import ContextError
from .protocol import DISPLAY_JAR, REFERENCE_PROFILE, Shell

_FIRMWARE = "V8-T653T01-LF1V632"
_MODES = {TV: 2, ARC: 16}
STATE_COMMAND = (
    f'out=$(settings get global {OUTPUT_SETTING}); '
    'case "$out" in 2|16) echo "mode=$out" ;; *) echo "mode=unknown" ;; esac; '
    + ROUTE_COMMAND
)


def _matches(mode, route):
    return type(mode) is int and isinstance(route, str) and _MODES.get(route) == mode


def supported(firmware: str | None, extras: dict) -> bool:
    """Only explicit, verified output preferences can authorize a switch."""
    return firmware == _FIRMWARE and _matches(extras.get("audio_output_mode"), extras.get("audio_route"))


def _read_state(response):
    lines = response.strip().splitlines()
    if len(lines) != 2 or not (match := re.fullmatch("mode=(2|16)", lines[0])):
        return None
    mode = int(match[1])
    route = parse_route(lines[1])
    if not _matches(mode, route):
        return None
    return mode, route, lines[1].strip()


async def select_output(shell: Shell, target: str, guard: Callable[[], Awaitable[bool]]) -> str:
    """Change one preference. Never synthesize input or retry a write."""
    if target not in (TV, ARC):
        raise ValueError("Saída de áudio inválida.")
    original = _read_state(await shell(STATE_COMMAND))
    if not original:
        raise ContextError("A preferência de som e a rota de mídia não confirmam a saída atual.")
    mode, route, device = original
    if route == target:
        return target
    wanted = _MODES[target]
    # Device text is strictly allowlisted by parse_route. Check the route and
    # the preference again on the TV before changing either explicit target.
    command = (
        f'if [ "$(getprop ro.software.version_id)" = "{_FIRMWARE}" ] '
        f'&& [ "$(getprop ro.product.device)" = "{REFERENCE_PROFILE.device}" ] '
        f'&& [ "$(getprop ro.build.version.release)" = "{REFERENCE_PROFILE.android_version}" ] '
        f'&& [ "$(sha256sum {DISPLAY_JAR} | cut -c 1-64)" = "{REFERENCE_PROFILE.jar_sha256}" ] '
        f'&& [ "$({ROUTE_COMMAND} | sed -E \'s/^ +//;s/ +$//\')" = "{device}" ] '
        f'&& [ "$(settings get global {OUTPUT_SETTING})" = "{mode}" ] '
        f'&& settings put global {OUTPUT_SETTING} {wanted}; '
        'then echo TCL_AUDIO_SENT; else echo TCL_AUDIO_STOP; fi'
    )
    if await guard() is not True:
        raise ContextError("Tela desligada ou vínculo ADB alterado antes da troca de áudio.")
    if (await shell(command)).strip() != "TCL_AUDIO_SENT":
        raise ContextError("A saída mudou ou a TCL recusou a troca direta.")
    for delay in (0.6, 1.2, 2.0):
        await asyncio.sleep(delay)
        current = _read_state(await shell(STATE_COMMAND))
        if current and current[:2] == (wanted, target):
            return target
    raise ContextError("A TV não confirmou a nova saída de mídia. Confira o áudio.")
