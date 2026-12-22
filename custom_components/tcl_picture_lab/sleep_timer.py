"""Android idle sleep policy. Independent of input-specific picture profiles."""

from dataclasses import dataclass
import re

from .protocol import Shell


READ_TIMER = (
    "am get-current-user; settings --user current get secure sleep_timeout; "
    "settings --user current get system screen_off_timeout; "
    "dumpsys power | grep -E '^(Attentive timeout:|Sleep timeout:|Screen off timeout:)'; "
    "am get-current-user"
)
MAX_SECONDS = 12 * 3600


class TimerError(ValueError):
    """The Android power policy could not be confirmed."""


@dataclass(frozen=True)
class SleepTimer:
    user: int
    seconds: int
    minimum: int
    maximum: int

    def validate(self, seconds: int) -> None:
        if type(seconds) is not int or not self.minimum <= seconds <= self.maximum:
            raise TimerError(f"Informe de {self.minimum} a {self.maximum} segundos inteiros.")


async def read_timer(shell: Shell) -> SleepTimer:
    """Require matching configured and effective limits for the same Android user."""
    response = "\n".join((await shell(READ_TIMER)).strip().splitlines())
    match = re.fullmatch(
        r"([0-9]{1,9})\n([0-9]{1,9})\n([0-9]{1,9})\n"
        r"Attentive timeout: (-1|[0-9]{1,9}) ms\n"
        r"Sleep timeout: ([0-9]{1,9}) ms\nScreen off timeout: ([0-9]{1,9}) ms\n([0-9]{1,9})",
        response,
    )
    if not match:
        raise TimerError("Tempo de repouso não confirmado pelo Android.")
    user, sleep, screen, attentive, effective, effective_screen, end_user = map(int, match.groups())
    if user != end_user or sleep != effective or screen != effective_screen or screen <= 0 or sleep % 1000:
        raise TimerError("Usuário ou política de energia divergente.")
    minimum = max(60, (screen + 999) // 1000)
    maximum = min(MAX_SECONDS, attentive // 1000) if attentive >= 0 else MAX_SECONDS
    timer = SleepTimer(user, sleep // 1000, minimum, maximum)
    timer.validate(timer.seconds)
    return timer


async def set_timer(shell: Shell, expected: SleepTimer, seconds: int) -> SleepTimer:
    """Change one secure setting, never screen-off, CEC, or a global power policy."""
    expected.validate(seconds)
    current = await read_timer(shell)
    if expected != current:
        raise TimerError("A política de repouso mudou. Aguarde a próxima leitura.")
    if seconds == current.seconds:
        return current
    command = (
        f'[ "$(am get-current-user)" = "{current.user}" ] && '
        f'[ "$(settings --user {current.user} get secure sleep_timeout)" = "{current.seconds * 1000}" ] && '
        f"settings --user {current.user} put secure sleep_timeout {seconds * 1000} && echo TCL_TIMER_OK"
    )
    if (await shell(command)).strip() != "TCL_TIMER_OK":
        raise TimerError("O Android não confirmou o comando de repouso.")
    actual = await read_timer(shell)
    if actual != SleepTimer(current.user, seconds, current.minimum, current.maximum):
        raise TimerError("A política de repouso não confirmou o ajuste. Confira o valor na TV.")
    return actual
