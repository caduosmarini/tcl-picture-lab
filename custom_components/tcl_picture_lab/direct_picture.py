"""Select the current HDMI picture preset without driving the settings UI."""

from dataclasses import replace

from .context import ContextError
from .picture_extras import FOCUS, mode_options
from .protocol import PictureController, REFERENCE_PROFILE, Shell
from .source_probe import PictureObservation, SourceProbe

# Current input, normal picture field, apply and save. Never use this setter
# in a saved preset: the mode itself is part of the identity of a preset.
_PROFILE = replace(
    REFERENCE_PROFILE,
    firmware="V8-T653T01-LF1V632",
    settings={
        "picture_mode": replace(
            REFERENCE_PROFILE.settings["picture_mode"], setter=26,
            setter_prefix=(0,), setter_suffix=(2, 2),
        ),
    },
)


def supported(firmware: str | None, observation: PictureObservation | None) -> bool:
    """Only enable input and mode families confirmed on real hardware."""
    return bool(
        firmware == _PROFILE.firmware and observation and observation.current_identified
        and observation.input.source in ("HDMI1", "HDMI2", "HDMI3", "HDMI4")
        and observation.input.signal in ("unknown", "dolby_vision")
        and observation.picture_mode in mode_options(51)
    )


async def set_mode(shell: Shell, probe: SourceProbe, expected: PictureObservation, code: int) -> int:
    """Apply one compatible mode and re-confirm the source, signal and readback."""
    if not supported(_PROFILE.firmware, expected):
        raise ContextError("A seleção direta exige HDMI e um modo compatível confirmado.")
    if type(code) is not int or code not in mode_options(expected.picture_mode):
        raise ValueError("O modo solicitado não pertence à família atual.")
    controller = PictureController(shell, _PROFILE)

    async def guard():
        if await probe.observe_source() != expected.input or not await probe.screen_on():
            raise ContextError("A entrada, o sinal ou a energia mudou durante a seleção do modo.")
        if (await shell(FOCUS)).strip() != "player":
            raise ContextError("A reprodução da HDMI não está em primeiro plano no painel da TV.")

    await guard()
    actual = await controller.set("picture_mode", code, expected_picture_mode=expected.picture_mode, guard=guard)
    if await probe.observe(lambda: controller.read("picture_mode")) != replace(expected, picture_mode=code):
        raise ContextError("A TV mudou de contexto após a seleção do modo. Confira o ajuste.")
    if not await probe.screen_on():
        raise ContextError("A TV não confirmou o painel ligado após a troca.")
    return actual
