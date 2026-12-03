"""List Stripe events from the last 24 hours with a failed or overdue delivery.

Stripe's `delivery_success=false` filter returns events that are still pending
or that failed every delivery attempt. An event still inside
`PAYMENT_CANARY_TIMEOUT_SECONDS` with `pending_webhooks > 0` is in flight and
does not fail this check. This read accepts `rk_live_`, `rk_test_`, and
`sk_test_`, and rejects `sk_live_`.
"""

import time
from collections.abc import Callable
from typing import Any

import stripe

from payment_canary.checks.base import CheckFailure
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.keys import KeyPurpose, StripeKeyError, validate_stripe_api_key
from payment_canary.models import CheckResult
from payment_canary.stripe_api import open_stripe_client, public_stripe_error

CHECK_NAME = "stripe.failed_deliveries"
LOOKBACK_SECONDS = 24 * 60 * 60
MAX_PAGES = 10
_SHOWN = 10


class StripeFailedDeliveriesCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Clock | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or SystemClock()
        self._now = now or time.time

    def run(self) -> CheckResult:
        started = self._clock.monotonic()
        try:
            detail = self._execute()
            ok = True
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, self._clock.monotonic() - started),
        )

    def _execute(self) -> str:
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
            problems = self._problems(client, api_key)
        finally:
            from payment_canary.checks.stripe_roundtrip import _close_http_client

            _close_http_client(http_client)
        if problems:
            shown = "; ".join(problems[:_SHOWN])
            extra = len(problems) - _SHOWN
            suffix = f" and {extra} more." if extra > 0 else "."
            raise CheckFailure(f"Failed or overdue webhook deliveries: {shown}{suffix}")
        return "No failed or overdue webhook deliveries in the last 24h."

    def _problems(self, client: stripe.StripeClient, api_key: str) -> list[str]:
        now = int(self._now())
        created_gte = now - LOOKBACK_SECONDS
        timeout = self._settings.stripe.timeout_seconds
        found: list[str] = []
        starting_after: str | None = None
        for _ in range(MAX_PAGES):
            params: dict[str, Any] = {
                "limit": 100,
                "delivery_success": False,
                "created": {"gte": created_gte},
            }
            if starting_after is not None:
                params["starting_after"] = starting_after
            try:
                page = client.v1.events.list(params)
            except stripe.StripeError as exc:
                raise CheckFailure(
                    "Stripe error while listing events: " + public_stripe_error(exc, api_key)
                ) from exc
            data = list(getattr(page, "data", []) or [])
            for event in data:
                problem = _problem(event, now=now, timeout=timeout, api_key=api_key)
                if problem:
                    found.append(problem)
            if not data or not getattr(page, "has_more", False):
                return found
            last_id = getattr(data[-1], "id", None)
            if not isinstance(last_id, str) or not last_id:
                return found
            starting_after = last_id
        if found:
            return found
        raise CheckFailure(
            "Stopped after 10 pages of events with delivery_success=false in the last 24h."
        )


def _problem(event: Any, *, now: int, timeout: float, api_key: str) -> str | None:
    if getattr(event, "livemode", None) is True and not api_key.startswith("rk_live_"):
        identifier = getattr(event, "id", "")
        raise CheckFailure(f"Event {identifier} is livemode. payment-canary stopped.")
    event_id = getattr(event, "id", None)
    if not isinstance(event_id, str) or not event_id:
        raise CheckFailure("Event has no id in the Stripe response.")
    pending = getattr(event, "pending_webhooks", None)
    if isinstance(pending, bool) or not isinstance(pending, int):
        raise CheckFailure(f"Event {event_id} did not include a numeric pending_webhooks.")
    created = getattr(event, "created", None)
    if isinstance(created, bool) or not isinstance(created, int):
        raise CheckFailure(f"Event {event_id} did not include a numeric created time.")
    age = now - created
    if pending > 0 and age < timeout:
        return None
    if pending > 0:
        return f"{event_id} (pending_webhooks={pending}, age={age}s)"
    return f"{event_id} (delivery failed)"
