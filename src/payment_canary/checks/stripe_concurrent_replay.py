"""POST 3 copies of one signed Stripe event at the same moment."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure, CheckUnverified
from payment_canary.checks.stripe_replay import StripeReplayCheck
from payment_canary.config import Settings
from payment_canary.events import payload_is_livemode, payment_intent_id_from_payload
from payment_canary.models import CheckResult
from payment_canary.state import (
    PaymentState,
    duplicate_processing_detail,
    fetch_payment_state,
    lost_event_detail,
)
from payment_canary.webhooks import post_signed_webhook, require_http_url, require_webhook_secret

CHECK_NAME = "stripe.concurrent_replay"


class StripeConcurrentReplayCheck:
    name = CHECK_NAME

    def __init__(self, settings: Settings, *, catalog: RunCatalog | None = None) -> None:
        self._settings = settings
        self._catalog = catalog if catalog is not None else RunCatalog()

    def run(self) -> CheckResult:
        started = time.monotonic()
        try:
            detail, ok, unverified = self._execute(), True, False
        except CheckUnverified as exc:
            detail, ok, unverified = str(exc), False, True
        except CheckFailure as exc:
            detail, ok, unverified = str(exc), False, False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, time.monotonic() - started),
            unverified=unverified,
        )

    def _execute(self) -> str:
        webhook = self._settings.webhook
        url = require_http_url(webhook.replay_url, webhook.replay_url_name())
        secret = require_webhook_secret(webhook.secret)
        copies = 3
        if webhook.state_url:
            require_http_url(webhook.state_url, "STATE_URL")
        payload = StripeReplayCheck(self._settings, catalog=self._catalog)._payload()
        if payload_is_livemode(payload):
            raise CheckFailure("Event is livemode. payment-canary will not replay it.")
        ref = payment_intent_id_from_payload(payload)
        timeout = self._settings.stripe.http_timeout_seconds
        before = _read_state(webhook, ref, timeout) if webhook.state_url else None
        _post_together(url, payload, secret, int(time.time()), copies, timeout)
        if before is None:
            raise CheckUnverified(
                f"Delivered the event {copies} times at once for {ref}. "
                "STATE_URL is not set, so idempotency is unverified."
            )
        after = _read_state(webhook, ref, timeout, missing_is_zero=False)
        _require_concurrent(before, after, copies)
        delivered = after.deliveries - before.deliveries
        applied = after.applied - before.applied
        return (
            f"Delivered the event {copies} times at once for {ref}. "
            f"STATE_URL status is {after.status}. "
            f"Concurrent deliveries increased by {delivered} and applied increased by {applied}."
        )


def _read_state(webhook, ref: str, timeout: float, *, missing_is_zero: bool = True) -> PaymentState:
    with httpx.Client(timeout=timeout) as client:
        return fetch_payment_state(
            client,
            webhook.state_url,
            provider="stripe",
            ref=ref,
            token=webhook.state_token,
            missing_is_zero=missing_is_zero,
        )


def _post_together(
    url: str, payload: str, secret: str, timestamp: int, copies: int, timeout: float
) -> None:
    """POST one signed body from `copies` threads released by one barrier."""
    barrier = threading.Barrier(copies)
    errors: list[BaseException] = []

    def once(attempt: int) -> None:
        try:
            with httpx.Client(timeout=timeout) as client:
                barrier.wait(30)
                post_signed_webhook(client, url, payload, secret, timestamp, attempt=attempt)
        except threading.BrokenBarrierError as exc:
            raise CheckFailure("Concurrent replay did not start every POST together.") from exc
        except Exception:
            barrier.abort()
            raise

    with ThreadPoolExecutor(max_workers=copies) as pool:
        futures = [pool.submit(once, number) for number in range(1, copies + 1)]
    for future in futures:
        error = future.exception()
        if error is not None:
            errors.append(error)
    if not errors:
        return
    first = errors[0]
    if isinstance(first, CheckFailure):
        raise first
    raise CheckFailure(f"Concurrent replay POST failed: {type(first).__name__}.")


def _require_concurrent(before: PaymentState, after: PaymentState, copies: int) -> None:
    deliveries, applied = after.deliveries - before.deliveries, after.applied - before.applied
    if deliveries < 0 or applied < 0:
        raise CheckFailure(
            f"STATE_URL counters decreased (deliveries {deliveries}, applied {applied})."
        )
    if applied >= 2:
        raise CheckFailure(
            f"STATE_URL applied increased by {applied} during the concurrent replay. "
            + duplicate_processing_detail(applied)
        )
    if before.applied == 0 and after.applied == 0:
        raise CheckFailure(
            f"STATE_URL applied is {after.applied} after the concurrent replay; expected 1. "
            + lost_event_detail()
        )
    if deliveries < copies:
        raise CheckUnverified(
            f"STATE_URL deliveries increased by {deliveries} during the concurrent replay; "
            "the replay never reached the app."
        )
