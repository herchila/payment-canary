"""Contrato de un check. Los checks nuevos implementan `run` y devuelven `CheckResult`."""

from typing import Protocol

from payment_canary.models import CheckResult


class Check(Protocol):
    name: str

    def run(self) -> CheckResult:
        """Ejecuta el check. Las fallas esperadas viajan dentro de `CheckResult`."""


class CheckFailure(Exception):
    """Falla esperada. El mensaje es el detalle que ve el reporte."""
