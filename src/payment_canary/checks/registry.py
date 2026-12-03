"""Checks that `payment-canary run` executes, in order.

To add a check (a Mercado Pago adapter, for example), implement `Check` and
append it here. The runner and the renderer do not need to change.
"""

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import Check
from payment_canary.checks.stripe_drift import StripeDriftCheck
from payment_canary.checks.stripe_failed_deliveries import StripeFailedDeliveriesCheck
from payment_canary.checks.stripe_out_of_order import StripeOutOfOrderCheck
from payment_canary.checks.stripe_replay import StripeReplayCheck
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings


def build_checks(
    settings: Settings,
    *,
    clock: Clock | None = None,
    catalog: RunCatalog | None = None,
) -> list[Check]:
    active_clock = clock or SystemClock()
    shared = catalog if catalog is not None else RunCatalog()
    return [
        StripeRoundtripCheck(
            settings.stripe,
            clock=active_clock,
            catalog=shared,
            webhook_url=settings.webhook.url,
        ),
        StripeReplayCheck(settings, clock=active_clock, catalog=shared),
        StripeOutOfOrderCheck(settings, clock=active_clock, catalog=shared),
        StripeFailedDeliveriesCheck(settings, clock=active_clock),
        StripeDriftCheck(settings, clock=active_clock),
    ]
