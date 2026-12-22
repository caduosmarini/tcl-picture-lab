"""Confirmed media routes and navigation of the stock TCL audio menus."""

import asyncio
from dataclasses import dataclass
import hashlib
import re

from .context import ContextError
from .menu_session import SettingsSession, start_when_free
from .protocol import Shell

TV = "Alto-falantes da TV"
ARC = "ARC/eARC"
_OPTIONS = {
    TV: ("Alto-falante interno", "Internal Speaker", "Internal speaker", "TV Speakers"),
    ARC: ("HDMI ARC/eARC", "HDMI ARC", "HDMI eARC/ARC"),
}
_FIELDS = {
    "sound_mode": "sound_mode", "balance": "balance", "night_mode": "night_mode",
    "atmos": "atmos", "spdif_delay": "spdif_delay",
    **{f"eq{i}": f"eq_band_{i}" for i in range(7)},
}
ROUTE_COMMAND = (
    "dumpsys audio | sed -n '/^- STREAM_MUSIC:$/,/^- STREAM_/{ /^ *Devices:/p; }'"
    " | sed -E '/^ *Devices: (speaker|hdmi_arc|hdmi_earc)(\\([0-9a-fA-F]+\\))? *$/!s/.*/other/'"
)
AUDIO_COMMAND = (
    ROUTE_COMMAND + "; settings --user current list system | grep -E "
    "'^tcl_sys_audio_(" + "|".join(_FIELDS.values()) + ")=-?[0-9]{1,6}$'"
)


def parse_route(text: str) -> str | None:
    """A CEC acknowledgement or an eARC link alone does not establish routing."""
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if len(rows) != 1:
        return None
    if re.fullmatch(r"Devices: speaker(?:\(2\))?", rows[0]):
        return TV
    if re.fullmatch(r"Devices: (?:hdmi_arc(?:\(40000\))?|hdmi_earc(?:\(40001\))?)", rows[0]):
        return ARC
    return None


def parse_audio(text: str) -> dict:
    lines = text.splitlines()
    route = "\n".join(line for line in lines if not line.startswith("tcl_sys_audio_"))
    result = {"audio_route": parse_route(route)}
    for name, field in _FIELDS.items():
        numbers = re.findall(rf"^tcl_sys_audio_{field}=(-?[0-9]{{1,6}})$", text, re.MULTILINE)
        if len(numbers) == 1:
            result[name] = int(numbers[0])
    return result


_MAIN = "am start --user current -n com.android.tv.settings/.MainSettings -a android.settings.SETTINGS"
_SOUND = (
    "am start --user current -n com.android.tv.settings/com.tcl.settings.SoundActivity "
    "-a com.android.tv.action.VIEW_SOUND_SETTINGS"
)
_DISPLAY = ("Tela e som", "Display & Sound", "Display & sound")
_OUTPUTS = ("Configurações de saída de áudio", "Audio Output Settings", "Audio output settings")
_OUTPUT = ("Saída de áudio", "Audio Output", "Audio output")
_EQ = ("Equalizador", "Equalizer")
_OTHER = ("Outros ajustes", "Other settings", "Other Settings", "Advanced sound settings")
_SOUND_TITLE = ("Som", "Sound")
_FREQUENCIES = ("100Hz", "200Hz", "500Hz", "1KHz", "2KHz", "5KHz", "10KHz")

# Keep unrelated UI text (including network and profile names) off the HA bus.
_LABELS = (*_DISPLAY, *_OUTPUTS, *_OUTPUT, *_OPTIONS[TV], *_OPTIONS[ARC], *_EQ, *_OTHER, *_SOUND_TITLE, *_FREQUENCIES)
_WINDOW = (
    r"dumpsys window displays | sed -nE 's/^.*mCurrentFocus=Window\{([0-9a-f]+) u[0-9]+ "
    r"(com\.android\.tv\.settings(\/[^}]*)?|PopupWindow:[a-f0-9]+)\}$/\1/p'"
)
_DUMP = (
    'w=$(' + _WINDOW + '); if [ -n "$w" ]; then echo "window=$w"; '
    "uiautomator dump /proc/self/fd/1 2>/dev/null | grep -oE 'node [^>]+' | "
    "grep -F 'package=\"com.android.tv.settings\"' | grep -F 'enabled=\"true\"' | "
    r"""grep -E ' text="(""" + "|".join(_LABELS).replace("&", "&amp;") + r""")"|:id/(singleselect|radio_button)"' | """
    r"""sed -E '/:id\/(singleselect|radio_button)"/s/ text="[^"]*"/ text=""/; """
    r"""s/ (class|content-desc|package|hint)="[^"]*"//g; s/ [a-z-]+="false"//g; """
    r"""s/ resource-id="(com\.android\.tv\.settings|android):id\// id="/;s/ index="[0-9]+"//g'; """
    'echo "end=$(' + _WINDOW + ')"; else echo no_menu; fi'
)


@dataclass(frozen=True)
class _Row:
    name: str
    kind: str
    bounds: tuple[int, int, int, int]
    focused: bool
    selected: bool
    checked: bool

    @property
    def y(self):
        return (self.bounds[1] + self.bounds[3]) // 2


def _parse_menu(output):
    lines = output.strip().splitlines()
    match = re.fullmatch("window=([a-f0-9]{1,16})", lines[0]) if lines else None
    if not match or lines[-1] != f"end={match[1]}":
        raise ContextError("A janela de ajustes da TCL não está ativa ou mudou.")
    rows = []
    for line in lines[1:-1]:
        attrs = dict(re.findall(r'([a-z-]+)="([^"]*)"', line))
        rect = re.fullmatch(r"\[([0-9]{1,4}),([0-9]{1,4})\]\[([0-9]{1,4}),([0-9]{1,4})\]", attrs.get("bounds", ""))
        if not rect or attrs.get("enabled") != "true":
            raise ContextError("Item inválido no menu de áudio.")
        bounds = tuple(map(int, rect.groups()))
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            raise ContextError("Item fora da área visível do menu.")
        rows.append(_Row(attrs.get("text", "").replace("&amp;", "&"), attrs.get("id", ""),
                         bounds, attrs.get("focused") == "true", attrs.get("selected") == "true",
                         attrs.get("checked") == "true"))
    return match[1], rows


def _one(rows, names, kind):
    matches = [row for row in rows if row.name in names and row.kind == kind]
    if len(matches) != 1:
        raise ContextError("A TV não apresentou uma opção de áudio identificável.")
    return matches[0]


def _tap(row):
    return f"input tap {(row.bounds[0] + row.bounds[2]) // 2} {row.y}"


async def _step(shell, window, action, *, inspect=True, session=None):
    # Commands and labels are fixed. Recheck window identity at the point of input.
    if window is None:
        command = f"{action} >/dev/null 2>&1 && sleep 1.1 && echo accepted || echo failed"
        if session:
            command = start_when_free(command)
    else:
        command = f'if [ "$({_WINDOW})" = "{window}" ] && {action}; then echo accepted; else echo failed; fi'
    if inspect:
        command += "; sleep 0.72; " + _DUMP
    result = (await shell(command)).strip().splitlines()
    if result and result[0] == "TCL_MENU_BUSY":
        raise ContextError("Feche o painel atual da TV antes de trocar a saída.")
    if not result or result[0] != "accepted":
        raise ContextError("A janela de áudio mudou ou recusou a operação.")
    if inspect:
        view = "\n".join(result[1:])
        token, rows = _parse_menu(view)
        if session:
            session.remember(token)
        return token, rows, hashlib.sha256(view.encode()).hexdigest()


def _direction(rows, original, target):
    _one(rows, _OUTPUT, "popview_title")
    labels = {key: _one(rows, names, "tv_element_item_progress_left_text")
              for key, names in _OPTIONS.items()}
    checked = [row for row in rows if row.kind == "radio_button" and row.checked]
    if len(checked) != 1 or abs(checked[0].y - labels[original].y) > 3:
        raise ContextError("A saída marcada na TCL diverge da rota de áudio do Android.")
    focus = [row for row in rows if row.kind == "singleselect" and row.focused]
    if (len(focus) > 1 or abs(labels[original].y - labels[target].y) < 6
            or sum(row.selected for row in labels.values()) > 1):
        raise ContextError("O foco no seletor de áudio é ambíguo.")
    if focus and abs(focus[0].y - labels[target].y) <= 3 and labels[target].selected:
        return "CENTER"
    if focus and abs(focus[0].y - labels[original].y) > 3:
        raise ContextError("A TV moveu o foco para uma saída inesperada.")
    # A first D-pad event may simply leave touch mode. Never tap a radio button:
    # it can change its drawing without changing the actual STREAM_MUSIC route.
    return "UP" if labels[target].y < labels[original].y else "DOWN"


async def select_output(shell: Shell, target: str) -> str:
    if target not in (TV, ARC):
        raise ValueError("Saída de áudio inválida.")
    original = parse_route(await shell(ROUTE_COMMAND))
    if not original:
        raise ContextError("Não foi possível confirmar uma saída única de áudio.")
    if target == original:
        return original
    async with SettingsSession(shell) as session:
        await _choose(shell, original, target, session)
    for wait in (1.2, 1.8, 2.0):
        await asyncio.sleep(wait)
        if parse_route(await shell(ROUTE_COMMAND)) == target:
            return target
    raise ContextError("A TV não confirmou a nova saída de áudio. Verifique a conexão HDMI.")


async def _choose(shell, original, target, session):
    window, rows, view = await _step(shell, None, _MAIN, session=session)
    for names in (_DISPLAY, _OUTPUTS, _OUTPUT):
        window, rows, view = await _step(shell, window, _tap(_one(rows, names, "title")), session=session)
    for _ in range(3):
        direction = _direction(rows, original, target)
        if direction == "CENTER":
            break
        window, rows, view = await _step(shell, window, f"input keyevent KEYCODE_DPAD_{direction}", session=session)
    else:
        raise ContextError("A saída solicitada não recebeu foco.")
    if parse_route(await shell(ROUTE_COMMAND)) != original:
        raise ContextError("A rota de áudio mudou antes da confirmação.")
    # A remote can move focus inside the same popup while we check the route.
    # Compare the complete, filtered view again on-device at the point of input.
    confirm = (
        f"""[ "$(printf %s "$({_DUMP})" | sha256sum | cut -c 1-64)" = "{view}" ] """
        f"""&& [ "$({_WINDOW})" = "{window}" ] && input keyevent KEYCODE_DPAD_CENTER"""
    )
    await _step(shell, window, confirm, inspect=False)


async def open_equalizer(shell: Shell):
    await _open_sound_panel(shell, _EQ)


async def open_advanced_sound(shell: Shell):
    await _open_sound_panel(shell, _OTHER)


async def _open_sound_panel(shell, labels):
    async with SettingsSession(shell) as session:
        window, rows, _ = await _step(shell, None, _SOUND, session=session)
        _one(rows, _SOUND_TITLE, "page_title")
        _, rows, _ = await _step(shell, window, _tap(_one(rows, labels, "title")), session=session)
        if not any(row.name in labels and row.kind in ("page_title", "popview_title") for row in rows):
            raise ContextError("O painel de som não abriu. Confira a saída e o modo de som na TV.")
        session.leave_open()
