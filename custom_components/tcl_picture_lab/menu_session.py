"""Dismiss only the TV settings windows observed during an automatic selection."""

import re

from .context import ContextError
from .transport import TransportError

# Report only a Settings/popup window token. Do not export the user's app name.
FOCUS = (
    "dumpsys window displays | sed -nE '/mCurrentFocus=/ { "
    r"s@^.*mCurrentFocus=Window\{([0-9a-f]+) u[0-9]+ (com\.android\.tv\.settings(/[^}]*)?|PopupWindow:[a-f0-9]+)\}$@owned:\1@; "
    r"/^owned:/!s/^.*mCurrentFocus=Window\{[0-9a-f]+ u[0-9]+ [^}]+\}$/outside/; "
    r"/^(owned:[0-9a-f]+|outside)$/!s/.*/unknown/; p; }'"
)


def start_when_free(command):
    """Do not take over or later dismiss an already-open settings panel."""
    return f'if [ "$({FOCUS})" = outside ]; then {command}; else echo TCL_MENU_BUSY; fi'


def close_command(tokens):
    """Stop before sending a key to the player, another popup or an unknown window."""
    allowed = "|".join(f"owned:{token}" for token in sorted(tokens))
    return (
        f'focus() {{ {FOCUS}; }}; '
        # ESCAPE dismisses a TCL overlay even when BACK is ignored. The
        # popup and its underlying panel may each require their own key.
        'for key in ESCAPE BACK ESCAPE BACK ESCAPE; do '
        'w=$(focus); case "$w" in '
        f'{allowed}) input keyevent KEYCODE_$key || break; sleep 0.65 ;; '
        '*) break ;; esac; done; '
        'if [ "$(focus)" = outside ]; then echo TCL_MENU_CLOSED; else echo TCL_MENU_UNCONFIRMED; fi'
    )


class SettingsSession:
    """Track the audio menu stack or a picture overlay, including failed operations."""

    def __init__(self, shell):
        self.shell = shell
        self.tokens = set()

    async def __aenter__(self):
        return self

    def remember(self, token):
        if not re.fullmatch("[a-f0-9]{1,16}", token):
            raise ContextError("Identificador inválido da janela TCL.")
        self.tokens.add(token)

    def leave_open(self):
        """The user explicitly requested a panel and its title was verified."""
        self.tokens.clear()

    async def __aexit__(self, exc_type, exc, tb):
        if not self.tokens:
            return
        try:
            result = await self.shell(close_command(self.tokens))
        except TransportError:
            if exc is None:
                raise
            return
        if result.strip() != "TCL_MENU_CLOSED" and exc is None:
            raise ContextError("Ajuste enviado. Confira a TV, pois o fechamento do menu não foi confirmado.")
