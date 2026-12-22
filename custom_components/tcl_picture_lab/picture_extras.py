"""Opt-in picture operations, invoked under the coordinator's operation lock."""

from dataclasses import replace
import hashlib
import re
from xml.etree import ElementTree

from .context import ContextError
from .menu_session import SettingsSession, start_when_free
from .protocol import DISPLAY_JAR, PictureController, REFERENCE_PROFILE, Shell, parse_parcel
from .source_probe import (
    POWER_COMMAND, PictureObservation, SourceProbe, input_identifier, normalize_signal, screen_is_on,
)

# The menu exposes a different set of choices for each family of modes.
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
    if not await probe.screen_on() or await probe.observe_source() != expected.input:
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


# The G08 menu has its own mode table. The scope of the first parameter of
# setPictureMode on other models is undocumented. Never guess this selector.
_PANEL = "com.android.tv.settings/com.tcl.settings.PictureActivity"
_OPEN = start_when_free(f"am start -W -a android.settings.DISPLAY_SETTINGS -n {_PANEL} | grep '^Status:'")
_TITLES = ("Pré-definição de imagens", "Picture Mode", "Picture mode", "Modo de imagem", "Modo de Imagem")
_ALIASES = {
    0: ("Standard",), 1: ("Vivid",), 2: ("Mild",), 3: ("Studio",),
    4: ("Stadium",), 5: ("Game",), 60: ("FILMMAKER MODE",),
}
_LABELS = {code: (name, *_ALIASES.get(code, ())) for code, name in MODES.items()}
_ALLOWED = "|".join((*_TITLES, *(label for group in _LABELS.values() for label in group)))

# TCL's PictureActivity and SoundActivity share the same overlay window name.
# Pin the window token AND require the picture-specific title and resource IDs.
_WINDOW = (
    "dumpsys window displays | sed -nE '/mCurrentFocus=/ { "
    r"s@^.*mCurrentFocus=Window\{([0-9a-fA-F]+) u([0-9]+) com\.android\.tv\.settings"
    r"(/com\.tcl\.settings\.PictureActivity)?\}$@picture:\1:\2@; "
    r"/^picture:/!s/.*/other/; p; }'"
)
# Filter text and metadata on the TV, before the ADB response reaches HA.
# No accessibility dump is saved to a file.
_DUMP = (
    "uiautomator dump /proc/self/fd/1 2>/dev/null | "
    r"""grep -oE '<(hierarchy [^>]+|node [^>]+|/node|/hierarchy)>' | """
    r"""sed -nE '/^<hierarchy /,/^<\/hierarchy>/ { """
    r"""s/ (content-desc|class|hint)="[^"]*"//g; """
    rf"""/ text="({_ALLOWED})"/!s/ text="[^"]*"/ text=""/g; """
    r"""/ resource-id="(com\.android\.tv\.settings|android):id\/(title|tv_element_switch_text|operate_option_title)"/!s/ resource-id="[^"]+"/ resource-id="other"/g; """
    r"""/ package="com\.android\.tv\.settings"/!s/ package="[^"]*"/ package="other"/g; p; }'"""
)
_TREE = (
    f'win=$({_WINDOW}); case "$win" in picture:*) '
    f'ui=$({_DUMP}); {POWER_COMMAND}; echo __TCL_VIEW__; '
    f'[ "$win" = "$({_WINDOW})" ] && printf "%s\\n%s\\n" "$win" "$ui" ;; '
    "*) echo TCL_OTHER_WINDOW ;; esac"
)


async def _menu(shell, previous_window=None):
    response = (await shell(_TREE)).replace("\r\n", "\n").strip()
    power, _, view = response.partition("__TCL_VIEW__\n")
    if not screen_is_on(power):
        raise ContextError("A TV não confirmou a tela ligada e o painel de imagem.")
    window, _, xml = view.partition("\n")
    if (not re.fullmatch(r"picture:[0-9a-fA-F]+:[0-9]+", window)
            or (previous_window is not None and window != previous_window)):
        raise ContextError("Janela do painel de imagem não confirmada.")
    if len(xml) > 200000 or "<!" in xml:
        raise ContextError("Árvore de controles inválida.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as error:
        raise ContextError("O Android não entregou a lista de modos de imagem.") from error
    nodes = list(root.iter("node"))
    focused = [node for node in nodes if node.get("focused") == "true"]
    if (root.tag != "hierarchy" or len(focused) != 1 or focused[0].get("enabled") != "true"
            or any(node.get("package") != "com.android.tv.settings" for node in nodes)):
        raise ContextError("O foco do painel de imagem não foi confirmado.")
    return window, xml, nodes, focused[0]


def _matches(node, name, labels):
    return (node.get("resource-id") in {f"android:id/{name}", f"com.android.tv.settings:id/{name}"}
            and node.get("text") in labels and node.get("enabled") == "true")


def _verify_row(focused, current):
    # The row has no resource ID of its own on G08.
    if (not all(focused.get(key) == "true" for key in ("focusable", "clickable", "selected"))
            or sum(_matches(node, "title", _TITLES) for node in focused.iter()) != 1
            or sum(_matches(node, "tv_element_switch_text", _LABELS[current]) for node in focused.iter()) != 1):
        raise ContextError("O foco não está na linha do modo de imagem confirmado.")


def _next_step(nodes, focused, current, requested):
    """Return one proven adjacent change. Arrow keys apply immediately on G08."""
    if (sum(_matches(node, "operate_option_title", _TITLES) for node in nodes) != 1
            or focused.get("text") not in _LABELS[current] or focused.get("selected") != "true"):
        raise ContextError("O carrossel de modos não confirmou a seleção atual.")
    visible = []
    choices = mode_options(current)
    for node in nodes:
        if node.get("focusable") != "true":
            continue
        name = node.get("text")
        code = next((key for key in choices if name in _LABELS[key]), None)
        if code is None or node.get("resource-id") or node.get("enabled") != "true":
            raise ContextError("Opção desconhecida ou indisponível no carrossel de imagem.")
        visible.append(code)
    if len(set(visible)) != len(visible) or current not in visible or requested not in visible:
        raise ContextError("A origem ou o destino não está visível de forma única.")
    if current in _DOLBY_MODES and visible != list(_DOLBY_MODES):
        raise ContextError("A sequência de opções Dolby não corresponde à confirmada.")
    index = visible.index(current)
    if visible.index(requested) > index:
        return "RIGHT", visible[index + 1]
    return "LEFT", visible[index - 1]


async def _press(shell, probe, expected, window, xml, key):
    """Verify the same input, firmware, menu and focused item when sending one key."""
    source = expected.input
    signal = await probe.signal_provider(source.source, source.raw_input)
    if normalize_signal(signal) != source.signal:
        raise ContextError("O sinal mudou durante a seleção do modo.")
    digest = hashlib.sha256(xml.encode("utf-8")).hexdigest()
    command = (
        f"""[ "$({_WINDOW})" = '{window}' ] && """
        f"""[ "$(printf %s "$({_DUMP})" | sha256sum | cut -c 1-64)" = '{digest}' ] && """
        f"""[ "$(sha256sum {DISPLAY_JAR} | cut -c 1-64)" = '{REFERENCE_PROFILE.jar_sha256}' ] && """
        f"""[ "$({_WINDOW})" = '{window}' ] && [ "$(getprop sys.tcl.inputid)" = '{source.raw_input}' ] """
        f"&& input keyevent KEYCODE_DPAD_{key} && sleep 0.3 && service call tcl_tv_display 27 || echo TCL_MODE_STOP"
    )
    result = (await shell(command)).strip()
    if result == "TCL_MODE_STOP":
        raise ContextError("O painel, o foco ou a entrada mudou. Confira o modo na TV.")
    return parse_parcel(result)


async def set_mode(shell: Shell, probe: SourceProbe, expected: PictureObservation, code: int) -> int:
    """Select a mode on identified HDMI, using only guarded steps observed on the TV."""
    _require_current(expected)
    current = expected.picture_mode
    options = mode_options(current)
    if type(code) is not int or code not in options:
        raise ValueError("O modo de origem ou de destino não está mapeado para esta entrada.")
    raw = expected.input.raw_input
    if (expected.input.source not in ("HDMI1", "HDMI2", "HDMI3", "HDMI4")
            or input_identifier(raw) != raw):
        raise ContextError("A troca de modo pelo menu exige uma entrada HDMI confirmada.")
    controller = PictureController(shell)

    async def confirm(wanted):
        if not await probe.screen_on() or await probe.observe(lambda: controller.read("picture_mode")) != wanted:
            raise ContextError("A tela, a fonte ou o modo de imagem não corresponde ao esperado.")

    await confirm(expected)
    if code == current:
        return code
    if (await shell(_OPEN)).strip() != "Status: ok":
        raise ContextError("O painel de imagem não abriu.")
    async with SettingsSession(shell) as session:
        await _choose_mode(shell, probe, expected, code, controller, session)
    await confirm(replace(expected, picture_mode=code))
    return code


async def _choose_mode(shell, probe, expected, code, controller, session):
    current = expected.picture_mode
    window, xml, _, focused = await _menu(shell)
    session.remember(window.split(":")[1])
    _verify_row(focused, current)
    if await _press(shell, probe, expected, window, xml, "CENTER") != current:
        raise ContextError("O modo de imagem mudou ao abrir o seletor.")
    visited = {current}
    while current != code:
        _, xml, nodes, focused = await _menu(shell, window)
        key, adjacent = _next_step(nodes, focused, current, code)
        if adjacent in visited:
            raise ContextError("O carrossel mudou de ordem durante a seleção.")
        actual = await _press(shell, probe, expected, window, xml, key)
        if actual == current:
            # The vendor may update Binder asynchronously. Retry only the read.
            actual = await controller.read("picture_mode")
        if actual != adjacent:
            raise ContextError("A TV não confirmou a mudança de modo. Confira o painel.")
        current = actual
        visited.add(current)
