"""Checks que ejecuta `payment-canary run`, en orden.

Para sumar un check (replay firmado, fuera de orden, entregas fallidas,
deriva de api_version o un adaptador de Mercado Pago) implementá `Check` y
agregalo a esta lista. El runner y el renderer no necesitan cambios.
"""

from payment_canary.checks.base import Check
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings


def build_checks(settings: Settings, *, clock: Clock | None = None) -> list[Check]:
    active_clock = clock or SystemClock()
    return [StripeRoundtripCheck(settings.stripe, clock=active_clock)]
