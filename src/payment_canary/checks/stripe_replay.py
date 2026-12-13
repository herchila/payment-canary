"""Replay one signed Stripe event to the webhook twice.

The event comes from the round trip in this run, unless `PAYMENT_CANARY_EVENT_ID`
is set, in which case that event is retrieved. Both POSTs send the same body and
the same `Stripe-Signature`. When `STATE_URL` is set, the check reads it before
the posts and again after them. It is ok when deliveries increased by at least
2, applied increased by at most 1, and applied afterwards is at least 1.
`applied` counts business-effect applications. A second application of an
already-succeeded payment increments it, and two of those during the replay
fail the check. Replaying an event the app already applied is ok. A 404
before the posts counts as 0 and 0.
"""

import time
from collections.abc import Callable

import httpx
import stripe

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure, CheckUnverified
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck, _close_http_client
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.events import (
    dump_event,
    payload_is_livemode,
    payment_intent_id_from_payload,
)
from payment_canary.keys import KeyPurpose, StripeKeyError, validate_stripe_api_key
from payment_canary.models import CheckResult
from payment_canary.state import fetch_payment_state, require_idempotent_replay
from payment_canary.stripe_api import open_stripe_client, public_stripe_error
from payment_canary.webhooks import post_signed_webhook, require_http_url, require_webhook_secret

CHECK_NAME = "stripe.replay"


class StripeReplayCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        catalog: RunCatalog | None = None,
        clock: Clock | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog if catalog is not None else RunCatalog()
        self._clock = clock or SystemClock()
        self._now = now or time.time

    def run(self) -> CheckResult:
        started = self._clock.monotonic()
        try:
            detail = self._execute()
            ok = True
            unverified = False
        except CheckUnverified as exc:
            detail = str(exc)
            ok = False
            unverified = True
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
            unverified = False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, self._clock.monotonic() - started),
            unverified=unverified,
        )

    def _execute(self) -> str:
        webhook = self._settings.webhook
        url = require_http_url(webhook.replay_url, webhook.replay_url_name())
        secret = require_webhook_secret(webhook.secret)
        if webhook.state_url:
            require_http_url(webhook.state_url, "STATE_URL")
        payload = self._payload()
        if payload_is_livemode(payload):
            raise CheckFailure("Event is livemode. payment-canary will not replay it.")
        ref = payment_intent_id_from_payload(payload)
        timestamp = int(self._now())
        timeout = self._settings.stripe.http_timeout_seconds
        with httpx.Client(timeout=timeout) as client:
            before = (
                fetch_payment_state(
                    client,
                    webhook.state_url,
                    provider="stripe",
                    ref=ref,
                    token=webhook.state_token,
                    missing_is_zero=True,
                )
                if webhook.state_url
                else None
            )
            for attempt in (1, 2):
                post_signed_webhook(
                    client,
                    url,
                    payload,
                    secret,
                    timestamp,
                    attempt=attempt,
                )
            if before is None:
                raise CheckUnverified(
                    f"Delivered event twice to the webhook (both 2xx) for {ref}. "
                    "STATE_URL is not set, so idempotency is unverified."
                )
            after = fetch_payment_state(
                client,
                webhook.state_url,
                provider="stripe",
                ref=ref,
                token=webhook.state_token,
            )
        require_idempotent_replay(before, after)
        return (
            f"Delivered event twice to the webhook for {ref}. "
            f"STATE_URL status is {after.status}. "
            f"Replay deliveries increased by {after.deliveries - before.deliveries} "
            f"and applied increased by {after.applied - before.applied}."
        )

    def _payload(self) -> str:
        event_id = self._settings.webhook.event_id
        if event_id:
            return self._fetch_event(event_id)
        if self._catalog.event_payload:
            return self._catalog.event_payload
        if self._catalog.roundtrip_attempted:
            raise CheckFailure(
                "No event is available from the round trip. "
                "Set PAYMENT_CANARY_EVENT_ID or fix the round trip."
            )
        outcome = StripeRoundtripCheck(
            self._settings.stripe,
            clock=self._clock,
            catalog=self._catalog,
            now=self._now,
            webhook_url=self._settings.webhook.url,
        ).run()
        if not outcome.ok or not self._catalog.event_payload:
            raise CheckFailure(f"Round trip did not produce an event: {outcome.detail}")
        return self._catalog.event_payload

    def _fetch_event(self, event_id: str) -> str:
        try:
            api_key = validate_stripe_api_key(
                self._settings.stripe.api_key,
                purpose=KeyPurpose.LIVE_READ,
            )
        except StripeKeyError as exc:
            raise CheckFailure(str(exc)) from exc
        client, http_client = open_stripe_client(
            api_key, self._settings.stripe.http_timeout_seconds
        )
        try:
            try:
                event = client.v1.events.retrieve(event_id)
            except stripe.StripeError as exc:
                raise CheckFailure(
                    f"Stripe error while retrieving event {event_id}: "
                    + public_stripe_error(exc, api_key)
                ) from exc
        finally:
            _close_http_client(http_client)
        if getattr(event, "livemode", None) is True:
            raise CheckFailure(f"Event {event_id} is livemode. payment-canary will not replay it.")
        return dump_event(event)
