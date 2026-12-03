"""Checks that `payment-canary run` executes, in order.

To add a check (signed replay, out-of-order delivery, failed deliveries,
api_version drift, or a Mercado Pago adapter), implement `Check` and append
it here. The runner and the renderer do not need to change.
"""

from payment_canary.checks.base import Check
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings


def build_checks(settings: Settings, *, clock: Clock | None = None) -> list[Check]:
    active_clock = clock or SystemClock()
    return [StripeRoundtripCheck(settings.stripe, clock=active_clock)]
