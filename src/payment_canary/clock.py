"""Reloj inyectable para que el polling se pueda testear sin esperas reales."""

import time
from typing import Protocol


class Clock(Protocol):
    def monotonic(self) -> float:
        """Segundos monotónicos."""

    def sleep(self, seconds: float) -> None:
        """Espera `seconds` segundos."""


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)
