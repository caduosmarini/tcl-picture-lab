"""Android idle sleep policy. Independent of input-specific picture profiles."""

from dataclasses import dataclass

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
