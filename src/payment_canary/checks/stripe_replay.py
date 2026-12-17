"""Replay one signed Stripe event.

The event comes from the round trip in this run, unless `PAYMENT_CANARY_EVENT_ID`
is set, in which case that event is retrieved.

Two modes:

- Lab, or any run whose replay URL is not `WEBHOOK_URL`: POST the same body
  and the same `Stripe-Signature` twice. When `STATE_URL` is set, read it
  before the posts and again after them. It is ok when deliveries increased
  by at least 2, applied increased by at most 1, and applied afterwards is
  at least 1. A 404 before the posts counts as 0 and 0.
- Real app (`STATE_URL` set and the replay URL is `WEBHOOK_URL`): wait until
  `STATE_URL` shows Stripe's own delivery, POST the event once, and fail
  unless `applied` is exactly 1. `applied` 0 is a lost event. `applied` 2
  or more is duplicate processing.

`applied` counts business-effect applications. A second application of an
already-succeeded payment increments it.
"""

import time
from collections.abc import Callable

import httpx
import stripe

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import Check, CheckFailure, CheckUnverified
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck, _close_http_client
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.deliveries import same_webhook_url
from payment_canary.events import (
    dump_event,
    payload_is_livemode,
    payment_intent_id_from_payload,
)
from payment_canary.keys import KeyPurpose, StripeKeyError, validate_stripe_api_key
from payment_canary.models import CheckResult
from payment_canary.state import (
    PaymentState,
    duplicate_processing_detail,
    fetch_payment_state,
    lost_event_detail,
    require_idempotent_replay,
)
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


def app_replay_selected(settings: Settings) -> bool:
    """True when replay must wait for Stripe's delivery to the app itself.

    The lab demo points the replay at a different host, so it keeps the
    two-post delta. A real app uses one webhook URL for Stripe and the replay.
    """
    webhook = settings.webhook
    if not webhook.state_url or not webhook.url:
        return False
    return same_webhook_url(webhook.replay_url, webhook.url)


def replay_check(
    settings: Settings,
    *,
    clock: Clock | None = None,
    catalog: RunCatalog | None = None,
) -> Check:
    """The replay check for this configuration."""
    if app_replay_selected(settings):
        return StripeAppReplayCheck(settings, clock=clock, catalog=catalog)
    return StripeReplayCheck(settings, clock=clock, catalog=catalog)


class StripeAppReplayCheck:
    """Wait for Stripe's delivery, replay once, and require applied == 1."""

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
        require_http_url(webhook.state_url, "STATE_URL")
        payload = StripeReplayCheck(
            self._settings,
            catalog=self._catalog,
            clock=self._clock,
            now=self._now,
        )._payload()
        if payload_is_livemode(payload):
            raise CheckFailure("Event is livemode. payment-canary will not replay it.")
        ref = payment_intent_id_from_payload(payload)
        timestamp = int(self._now())
        timeout = self._settings.stripe.http_timeout_seconds
        with httpx.Client(timeout=timeout) as client:
            before = self._wait_for_stripe_delivery(client, ref)
            post_signed_webhook(client, url, payload, secret, timestamp, attempt=1)
            after = fetch_payment_state(
                client,
                webhook.state_url,
                provider="stripe",
                ref=ref,
                token=webhook.state_token,
            )
        if after.applied == 0:
            raise CheckFailure("STATE_URL applied is 0; expected 1. " + lost_event_detail())
        if after.applied >= 2:
            raise CheckFailure(
                f"STATE_URL applied is {after.applied}; expected 1. "
                + duplicate_processing_detail(after.applied)
            )
        if after.applied != 1:
            raise CheckFailure(f"STATE_URL applied is {after.applied}; expected 1.")
        if after.deliveries < before.deliveries + 1:
            raise CheckFailure(
                "STATE_URL did not record the replay "
                f"(deliveries {before.deliveries} then {after.deliveries})."
            )
        return f"Stripe delivered the event for {ref}. Replayed it once. STATE_URL applied is 1."

    def _wait_for_stripe_delivery(self, client: httpx.Client, ref: str) -> PaymentState:
        webhook = self._settings.webhook
        deadline = self._clock.monotonic() + self._settings.stripe.timeout_seconds
        state = PaymentState(status="", deliveries=0, applied=0, updated_at="")
        while True:
            state = fetch_payment_state(
                client,
                webhook.state_url,
                provider="stripe",
                ref=ref,
                token=webhook.state_token,
                missing_is_zero=True,
            )
            if state.deliveries >= 1 and state.applied >= 1:
                return state
            if not self._wait(deadline):
                if state.deliveries >= 1:
                    raise CheckFailure(
                        f"STATE_URL recorded a delivery for {ref} but applied is still 0. "
                        + lost_event_detail()
                    )
                raise CheckFailure(
                    f"STATE_URL did not show Stripe's delivery for {ref} "
                    f"within {self._settings.stripe.timeout_seconds:g}s."
                )

    def _wait(self, deadline: float) -> bool:
        remaining = deadline - self._clock.monotonic()
        if remaining <= 0:
            return False
        self._clock.sleep(min(self._settings.stripe.poll_interval_seconds, remaining))
        return True
