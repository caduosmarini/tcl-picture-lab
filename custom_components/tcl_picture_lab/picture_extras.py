"""Opt-in picture operations, invoked under the coordinator's operation lock."""

from dataclasses import replace

from .context import ContextError
from .protocol import PictureController, REFERENCE_PROFILE, Shell
from .source_probe import PictureObservation, SourceProbe

# HDMI can remain in the TCL input property while an app has taken focus.
# Return one flag only. Never send app names, user IDs or window tokens to HA.
FOCUS = (
    "dumpsys window displays | awk '/Display: mDisplayId=/ { "
    "main=($0 ~ /Display: mDisplayId=0([^0-9]|$)/); if (main) screens++ } "
    "main && /mCurrentFocus=/ { n++; "
    r"if ($0 ~ /^[[:space:]]*mCurrentFocus=Window\{[0-9a-fA-F]+ u[0-9]+ com\.tcl\.tv\/com\.tcl\.(tv|player)\.TVActivity\}[[:space:]]*$/) tv++ "
    """} END { print (screens == 1 && n == 1 && tv == 1 ? "player" : "other") }'"""
)

_STANDARD_MODES = {
    0: "Padrão",
    1: "Vívido",
    2: "Suave",
    3: "Estúdio",
    4: "Estádio",
    5: "Jogo",
    60: "Filmmaker Mode",
}
_DOLBY_MODES = {51: "Dolby Visão IQ", 46: "Filme brilhante", 47: "Filme escuro"}
MODES = {**_STANDARD_MODES, **_DOLBY_MODES}


def mode_options(code: int | None) -> dict[int, str]:
    """Return only the family of the currently observed, mapped picture mode."""
    if type(code) is int:
        for family in (_STANDARD_MODES, _DOLBY_MODES):
            if code in family:
                return dict(family)
    return {}

# Keep experimental writes out of the normal picture settings and preset API.
# https://github.com/JJGantt/google-tv/blob/main/docs/TCL-DISPLAY-SERVICE.md
_PROFILE = replace(REFERENCE_PROFILE, settings={
    **REFERENCE_PROFILE.settings,
    # Window 0, apply and save. Check the actual toggle after writing.
    "blue_light_filter": replace(
        REFERENCE_PROFILE.settings["blue_light_filter"],
        setter=108, setter_prefix=(0,), setter_suffix=(2,),
    ),
    # Retain applyType=0 (current mode). Act 0 requests application without saving.
    "backlight": replace(REFERENCE_PROFILE.settings["backlight"], setter_suffix=(0,)),
})


def _require_current(expected: PictureObservation) -> None:
    if not expected or not expected.current_identified or type(expected.picture_mode) is not int:
        raise ContextError("Selecione uma entrada com modo de imagem identificado.")


async def _check_source(probe: SourceProbe, expected: PictureObservation) -> None:
    if await probe.observe_source() != expected.input or not await probe.screen_on():
        raise ContextError("A tela, a entrada ou o sinal mudou durante o ajuste.")


async def _adjust(shell, probe, expected, setting, value):
    _require_current(expected)
    controller = PictureController(shell, _PROFILE)
    controller.validate_setting(setting, value)
    await _check_source(probe, expected)
    result = await controller.set(
        setting,
        value,
        expected_picture_mode=expected.picture_mode,
        guard=lambda: _check_source(probe, expected),
    )
    if not await probe.screen_on() or await probe.observe(lambda: controller.read("picture_mode")) != expected:
        raise ContextError("O contexto mudou após o envio. Confira o ajuste na TV.")
    return result


async def set_filter(shell: Shell, probe: SourceProbe, expected: PictureObservation, enabled: bool) -> bool:
    """Set the TCL blue-light filter and confirm the effective state."""
    if type(enabled) is not bool:
        raise ValueError("O filtro exige um valor booleano.")
    return bool(await _adjust(shell, probe, expected, "blue_light_filter", int(enabled)))


async def set_temporary_backlight(shell: Shell, probe: SourceProbe, expected: PictureObservation, value: int) -> int:
    """Apply backlight to the current mode without requesting persistence."""
    return await _adjust(shell, probe, expected, "backlight", value)
