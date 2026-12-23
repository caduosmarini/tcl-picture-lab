"""Recognized image mode families for panel controls."""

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
