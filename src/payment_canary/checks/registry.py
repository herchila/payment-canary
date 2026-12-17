"""Checks that `payment-canary run` executes, in order.

Stripe checks run when `Settings.runs_stripe_checks` is true. Mercado Pago
checks are appended only when `MP_ACCESS_TOKEN` is set. The runner and the
renderer do not need to change when a check is added.
"""

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import Check
from payment_canary.checks.mp_reconcile import MercadoPagoReconcileCheck
from payment_canary.checks.mp_replay import MercadoPagoReplayCheck
from payment_canary.checks.mp_roundtrip import MercadoPagoRoundtripCheck
from payment_canary.checks.stripe_concurrent_replay import StripeConcurrentReplayCheck
from payment_canary.checks.stripe_drift import StripeDriftCheck
from payment_canary.checks.stripe_failed_deliveries import StripeFailedDeliveriesCheck
from payment_canary.checks.stripe_out_of_order import StripeOutOfOrderCheck
from payment_canary.checks.stripe_replay import replay_check
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.checks.stripe_signature import StripeSignatureCheck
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
    checks: list[Check] = []
    if settings.runs_stripe_checks():
        checks.extend(
            [
                StripeRoundtripCheck(
                    settings.stripe,
                    clock=active_clock,
                    catalog=shared,
                    webhook_url=settings.webhook.url,
                ),
                StripeConcurrentReplayCheck(settings, catalog=shared),
                replay_check(settings, clock=active_clock, catalog=shared),
                StripeOutOfOrderCheck(settings, clock=active_clock, catalog=shared),
                StripeFailedDeliveriesCheck(settings, clock=active_clock),
                StripeDriftCheck(settings, clock=active_clock),
                StripeSignatureCheck(settings),
            ]
        )
    if settings.mp.enabled:
        checks.extend(
            [
                MercadoPagoRoundtripCheck(settings, clock=active_clock, catalog=shared),
                MercadoPagoReplayCheck(settings, clock=active_clock, catalog=shared),
                MercadoPagoReconcileCheck(settings, clock=active_clock),
            ]
        )
    return checks
