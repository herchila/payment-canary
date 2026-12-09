"""Deliver related events for one PaymentIntent in reverse order.

The sequence is `payment_intent.created` then `payment_intent.succeeded`.
They are POSTed succeeded-first. `STATE_URL` must still report the expected
final status (default `succeeded`). Without `STATE_URL` the check is skipped
and nothing is sent.
"""

import time
from collections.abc import Callable

import httpx

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure, CheckUnverified
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.events import build_payment_intent_event
from payment_canary.models import CheckResult
from payment_canary.state import fetch_payment_state
from payment_canary.webhooks import (
    post_signed_webhook,
    require_http_url,
    require_webhook_secret,
)

CHECK_NAME = "stripe.out_of_order"


class StripeOutOfOrderCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        catalog: RunCatalog | None = None,
        clock: Clock | None = None,
        now: Callable[[], float] | None = None,
        run_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog if catalog is not None else RunCatalog()
        self._clock = clock or SystemClock()
        self._now = now or time.time
        self._run_id = run_id

    def run(self) -> CheckResult:
        started = self._clock.monotonic()
        unverified = False
        try:
            detail, skipped = self._execute()
            ok = not skipped
        except CheckUnverified as exc:
            detail = str(exc)
            ok = False
            skipped = False
            unverified = True
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
            skipped = False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, self._clock.monotonic() - started),
            skipped=skipped,
            unverified=unverified,
        )

    def _execute(self) -> tuple[str, bool]:
        webhook = self._settings.webhook
        if not webhook.state_url:
            return (
                "Skipped: STATE_URL is not set, so the final state cannot be checked.",
                True,
            )
        url = require_http_url(webhook.replay_url, webhook.replay_url_name())
        secret = require_webhook_secret(webhook.secret)
        state_url = require_http_url(webhook.state_url, "STATE_URL")
        payment_id = self._payment_id()
        created = int(self._now())
        suffix = self._run_id or payment_id
        created_event = build_payment_intent_event(
            event_id=f"evt_canary_created_{suffix}",
            event_type="payment_intent.created",
            payment_intent_id=payment_id,
            status="requires_payment_method",
            created=created,
        )
        succeeded_event = build_payment_intent_event(
            event_id=f"evt_canary_succeeded_{suffix}",
            event_type="payment_intent.succeeded",
            payment_intent_id=payment_id,
            status="succeeded",
            created=created + 1,
        )
        # Reverse the causal order: succeeded, then created.
        payloads = (succeeded_event, created_event)
        timestamp = created
        timeout = self._settings.stripe.http_timeout_seconds
        with httpx.Client(timeout=timeout) as client:
            for attempt, payload in enumerate(payloads, start=1):
                post_signed_webhook(client, url, payload, secret, timestamp, attempt=attempt)
            state = fetch_payment_state(
                client,
                state_url,
                provider="stripe",
                ref=payment_id,
                token=webhook.state_token,
            )
        expected = webhook.expected_status
        if state.status != expected:
            raise CheckFailure(
                f"STATE_URL status for {payment_id} is {state.status!r}; expected {expected!r}."
            )
        return (
            f"Delivered payment_intent.succeeded then payment_intent.created for {payment_id}. "
            f"STATE_URL status is {state.status}.",
            False,
        )

    def _payment_id(self) -> str:
        configured = self._settings.webhook.payment_intent_id
        if configured:
            return configured
        if self._catalog.payment_intent_id:
            return self._catalog.payment_intent_id
        if self._catalog.roundtrip_attempted:
            raise CheckFailure(
                "No PaymentIntent is available from the round trip. "
                "Set PAYMENT_CANARY_PAYMENT_INTENT_ID or fix the round trip."
            )
        outcome = StripeRoundtripCheck(
            self._settings.stripe,
            clock=self._clock,
            catalog=self._catalog,
            now=self._now,
            run_id=self._run_id,
            webhook_url=self._settings.webhook.url,
        ).run()
        if not outcome.ok or not self._catalog.payment_intent_id:
            detail = outcome.detail if outcome else "round trip returned nothing"
            raise CheckFailure(f"Round trip did not produce a PaymentIntent: {detail}")
        return self._catalog.payment_intent_id
