"""Request specific TCL settings panels under the coordinator's operation lock."""

import re

from .context import ContextError
from .protocol import Shell


_SETTINGS = "com.android.tv.settings"
_MENUS = {
    "picture_menu": ("android.settings.DISPLAY_SETTINGS", "com.tcl.settings.PictureActivity"),
    "sound_menu": ("com.android.tv.action.VIEW_SOUND_SETTINGS", "com.tcl.settings.SoundActivity"),
    "cec_menu": ("com.android.tv.settings.CEC", "com.tcl.settings.channel.InputControlActivity"),
    "caption_menu": ("android.settings.CAPTIONING_SETTINGS", ".system.CaptionSetupActivity"),
}
_SERVICE = "com.tcl.settings.ShowWindowService"
_ACTION = "com.tcl.settings.SHOW_WINDOW"
_CHECK_SERVICE = (
    f"cmd package query-services --user current -a {_ACTION} -p {_SETTINGS} | "
    r"grep -E '^[[:space:]]*(permission=|enabled=|exported=|name=com\.tcl\.settings\.ShowWindow)' "
    "|| echo unavailable"
)
# 'Starting service:' is printed before Android can reject a request. Require
# a clean exit and a single acknowledgement, keeping error details off HA.
_AUDIO_ONLY = (
    f"if result=$(am startservice --user current -n {_SETTINGS}/{_SERVICE} "
    f"-a {_ACTION} --es Type AudioOnly 2>&1) && "
    r"""[ "$(printf '%s\n' "$result" | sed 's/^Starting service: Intent .*$/started/')" = started ]; """
    "then echo TCL_AUDIO_REQUESTED; else echo failed; fi"
)


def _audio_service_available(response: str) -> bool:
    lines = [line.strip() for line in response.splitlines() if line.strip()]
    return (
        len(lines) == 3
        and lines[0] == f"name={_SERVICE}"
        and bool(re.fullmatch(r"enabled=true\s+exported=true(?:\s+directBootAware=(?:true|false))?", lines[1]))
        and lines[2] == "permission=null"
    )


async def open_menu(shell: Shell, key: str) -> None:
    """Request an allowed shortcut. Acceptance does not verify the panel state."""
    if key == "audio_only":
        if not _audio_service_available(await shell(_CHECK_SERVICE)):
            raise ContextError("O serviço de somente áudio não está disponível para chamadas externas.")
        if (await shell(_AUDIO_ONLY)).strip() != "TCL_AUDIO_REQUESTED":
            raise ContextError("O Android não confirmou o pedido de modo somente áudio.")
        return
    if key not in _MENUS:
        raise ValueError("Atalho de TV desconhecido.")
    action, activity = _MENUS[key]
    command = (
        f"am start -W --user current -a {action} -n {_SETTINGS}/{activity} "
        "2>/dev/null | grep '^Status:' || echo failed"
    )
    if (await shell(command)).strip() != "Status: ok":
        raise ContextError("O Android não confirmou a abertura do menu.")
