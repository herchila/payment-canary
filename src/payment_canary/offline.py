"""Offline `run`: locally signed synthetic events, no provider API calls.

Replay, concurrent replay, out-of-order, and signature checks reuse the same
classes as the Stripe test-mode run. Round trip, failed deliveries, and drift
need Stripe, so they are reported as not tested. Mercado Pago checks are not
tested either. Each mutating check gets its own payment id and event ids.
"""

import secrets
import time

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import Check
from payment_canary.checks.stripe_concurrent_replay import StripeConcurrentReplayCheck
from payment_canary.checks.stripe_out_of_order import StripeOutOfOrderCheck
from payment_canary.checks.stripe_replay import StripeReplayCheck
from payment_canary.checks.stripe_signature import StripeSignatureCheck
from payment_canary.config import ConfigError, Settings
from payment_canary.events import build_payment_intent_event
from payment_canary.models import CheckResult

_STRIPE_SKIP = "Not tested: offline mode does not call Stripe."
_MP_SKIP = "Not tested: offline mode does not call Mercado Pago."
_MP_CHECKS = ("mp.roundtrip", "mp.replay", "mp.reconcile")


class _NotTested:
    def __init__(self, name: str, detail: str) -> None:
        self.name = name
        self._detail = detail

    def run(self) -> CheckResult:
        return CheckResult(self.name, False, self._detail, 0.0, skipped=True)


def offline_banner(settings: Settings) -> str:
    text = (
        "Offline run: synthetic events signed locally. "
        "Stripe and Mercado Pago APIs were not called."
    )
    if not settings.webhook.state_url:
        text += " STATE_URL is not set, so the business effect was not verified."
    return text


def build_offline_checks(settings: Settings, *, run_id: str | None = None) -> list[Check]:
    if settings.webhook.event_id:
        raise ConfigError(
            "PAYMENT_CANARY_EVENT_ID retrieves an event from Stripe and cannot be "
            "used with offline mode."
        )
    token = run_id or secrets.token_hex(8)
    replay_id, concurrent_id, order_id = _payment_ids(settings, token)
    created = int(time.time())
    checks: list[Check] = [
        _NotTested("stripe.roundtrip", _STRIPE_SKIP),
        StripeConcurrentReplayCheck(
            settings,
            catalog=_catalog(
                event_id=f"evt_canary_offline_concurrent_{token}",
                payment_intent_id=concurrent_id,
                created=created,
            ),
        ),
        StripeReplayCheck(
            settings,
            catalog=_catalog(
                event_id=f"evt_canary_offline_replay_{token}",
                payment_intent_id=replay_id,
                created=created,
            ),
        ),
        StripeOutOfOrderCheck(
            settings,
            catalog=RunCatalog(payment_intent_id=order_id),
            run_id=token,
        ),
        _NotTested("stripe.failed_deliveries", _STRIPE_SKIP),
        _NotTested("stripe.drift", _STRIPE_SKIP),
        StripeSignatureCheck(settings),
    ]
    if settings.mp.enabled:
        checks.extend(_NotTested(name, _MP_SKIP) for name in _MP_CHECKS)
    return checks


def _payment_ids(settings: Settings, token: str) -> tuple[str, str, str]:
    webhook = settings.webhook
    replay_id = webhook.replay_payment_intent_id or f"pi_canary_offline_replay_{token}"
    concurrent_id = (
        webhook.concurrent_replay_payment_intent_id or f"pi_canary_offline_concurrent_{token}"
    )
    order_id = webhook.payment_intent_id or f"pi_canary_offline_order_{token}"
    ids = (replay_id, concurrent_id, order_id)
    if len(set(ids)) != 3:
        raise ConfigError(
            "Offline payment ids must be distinct so replay, concurrent replay, "
            "and out-of-order do not share state."
        )
    return ids


def _catalog(*, event_id: str, payment_intent_id: str, created: int) -> RunCatalog:
    payload = build_payment_intent_event(
        event_id=event_id,
        event_type="payment_intent.succeeded",
        payment_intent_id=payment_intent_id,
        status="succeeded",
        created=created,
    )
    return RunCatalog(event_payload=payload, payment_intent_id=payment_intent_id)
