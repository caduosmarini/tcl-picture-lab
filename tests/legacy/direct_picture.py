"""Select the current HDMI picture preset without driving the settings UI."""

import re

from custom_components.tcl_picture_lab.context import ContextError
from .picture_extras import FOCUS, mode_options
from .protocol import DISPLAY_JAR, REFERENCE_PROFILE, DisplayError, Shell, UnsupportedFirmware, parse_parcel
from .source_probe import TCL_HDMI, PictureObservation, SourceProbe

_FIRMWARE = "V8-T653T01-LF1V632"
_GET = "service call tcl_tv_display 27"
_UNSUPPORTED = "TCL_MODE_FIRMWARE"
_CHANGED = "TCL_MODE_CHANGED"


def supported(firmware: str | None, observation: PictureObservation | None) -> bool:
    """Only enable input and mode families confirmed on real hardware."""
    return bool(
        firmware == _FIRMWARE and observation and observation.current_identified
        and observation.input.source in ("HDMI1", "HDMI2", "HDMI3", "HDMI4")
        and isinstance(observation.input.raw_input, str) and observation.input.raw_input.isascii()
        and len(observation.input.raw_input) <= 80 and TCL_HDMI.fullmatch(observation.input.raw_input)
        and observation.input.signal in ("unknown", "dolby_vision")
        and type(observation.picture_mode) is int and observation.picture_mode in mode_options(51)
    )


def _command(expected: PictureObservation, code: int) -> str:
    """Check the exact inline Binder reply on the TV before authorizing a write."""
    current = expected.picture_mode
    # All audited Dolby mode codes are printable ASCII. Android may replace
    # the preview with dots. Reject any other preview, status or extra word.
    preview = {51: "[3.]", 46: "[.]", 47: "[/.]"}[current]
    pattern = (
        r"^Result: Parcel\([[:space:]]*00000000[[:space:]]+"
        rf"{current:08x}([[:space:]]+'[.]{{4}}{preview}[.]{{3}}')?\)$"
    )
    # Source and destination are allowlisted by set_mode before interpolation.
    source = f"""[ "$(getprop sys.tcl.inputid)" = '{expected.input.raw_input}' ]"""
    # Current input, normal picture field, apply and save. Never make this
    # setter available to saved presets or replay it after a lost response.
    apply = "echo TCL_NO_CHANGE" if current == code else (
        f"service call tcl_tv_display 26 i32 0 i32 {code} i32 2 i32 2"
    )
    return (
        f'if [ "$(getprop ro.product.device)" = "{REFERENCE_PROFILE.device}" ] '
        f'&& [ "$(getprop ro.build.version.release)" = "{REFERENCE_PROFILE.android_version}" ] '
        f'&& [ "$(getprop ro.software.version_id)" = "{_FIRMWARE}" ] '
        '&& [ -n "$(getprop ro.build.fingerprint)" ] '
        f'&& digest=$(sha256sum {DISPLAY_JAR}) '
        rf"""&& printf '%s\n' "$digest" | awk 'NR == 1 && NF == 2 && $1 == "{REFERENCE_PROFILE.jar_sha256}" """
        f"""&& $2 == "{DISPLAY_JAR}" {{ ok=1 }} END {{ exit !(NR == 1 && ok) }}'; then """
        f'if {source} && [ "$({FOCUS})" = player ] '
        f'&& initial=$({_GET}) '
        r"""&& [ "$(printf '%s\n' "$initial" | wc -l)" -eq 1 ] """
        rf"""&& printf '%s\n' "$initial" | grep -Eiq "{pattern}" """
        f'&& {source}; then '
        r"""printf '%s\n' "$initial"; """
        f'{apply} && {_GET} && {source} && [ "$({FOCUS})" = player ] '
        '&& echo TCL_MODE_END || echo TCL_MODE_UNCONFIRMED; '
        f'else echo {_CHANGED}; fi; else echo {_UNSUPPORTED}; fi'
    )


def _value(response: str) -> int:
    """Only single-value replies are valid for these two TCL transactions."""
    if not re.fullmatch(
        r"Result: Parcel\(\s*00000000\s+[0-9a-fA-F]{8}(?:\s+'[ -~]{8}')?\)", response
    ):
        raise DisplayError("A resposta do serviço de imagem da TV é inválida.")
    return parse_parcel(response)


async def set_mode(shell: Shell, probe: SourceProbe, expected: PictureObservation, code: int) -> int:
    """Guard one local operation with independent source and panel observations."""
    if not supported(_FIRMWARE, expected):
        raise ContextError("A seleção direta exige HDMI e um modo compatível confirmado.")
    if type(code) is not int or code not in mode_options(expected.picture_mode):
        raise ValueError("O modo solicitado não pertence à família atual.")

    async def guard():
        if await probe.observe_source() != expected.input or not await probe.screen_on():
            raise ContextError("A entrada, o sinal ou a energia mudou durante a seleção do modo.")

    await guard()
    result = (await shell(_command(expected, code))).strip().splitlines()
    if result == [_UNSUPPORTED]:
        raise UnsupportedFirmware("A TCL não confirmou o firmware para a troca direta.")
    if result == [_CHANGED]:
        raise ContextError("A entrada, o foco ou o modo de imagem mudou antes do ajuste.")
    if len(result) != 4 or result[-1] != "TCL_MODE_END":
        raise DisplayError("A TCL não confirmou completamente a operação. Confira o modo de imagem.")
    before, response, after, _ = result
    if _value(before) != expected.picture_mode:
        raise ContextError("O modo de imagem inicial mudou.")
    accepted = response == "TCL_NO_CHANGE" if expected.picture_mode == code else _value(response) == 1
    if not accepted or _value(after) != code:
        raise DisplayError("A TCL não confirmou o modo de imagem solicitado.")
    await guard()
    return code
