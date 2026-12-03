"""Stripe test-mode round trip.

Creates a PaymentIntent with automatic payment methods and redirects disabled,
confirms it with `pm_card_visa`, finds the
`payment_intent.succeeded` event for that payment, and waits until that
payment's webhook delivery has succeeded. The key is validated before any
connection is opened.
"""

import asyncio
import time
import uuid
from collections.abc import Callable
from typing import Any

import stripe

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import StripeSettings
from payment_canary.deliveries import endpoint_delivery_status, same_webhook_url
from payment_canary.events import dump_event
from payment_canary.keys import KeyPurpose, StripeKeyError, validate_stripe_api_key
from payment_canary.models import CheckResult
from payment_canary.stripe_api import open_stripe_client, public_stripe_error

CHECK_NAME = "stripe.roundtrip"
PAYMENT_METHOD = "pm_card_visa"
EVENT_TYPE = "payment_intent.succeeded"
CREATED_LOOKBACK_SECONDS = 600
MAX_EVENT_PAGES = 5


class StripeRoundtripCheck:
    name = CHECK_NAME

    def __init__(
        self,
        stripe_settings: StripeSettings,
        *,
        clock: Clock | None = None,
        run_id: str | None = None,
        now: Callable[[], float] | None = None,
        catalog: RunCatalog | None = None,
        webhook_url: str = "",
    ) -> None:
        self._stripe = stripe_settings
        self._clock = clock or SystemClock()
        self._run_id = run_id or str(uuid.uuid4())
        self._now = now or time.time
        self._catalog = catalog
        self._webhook_url = webhook_url.strip()

    def run(self) -> CheckResult:
        if self._catalog is not None:
            self._catalog.roundtrip_attempted = True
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
                self._stripe.api_key,
                purpose=KeyPurpose.PAYMENT_CREATE,
            )
        except StripeKeyError as exc:
            raise CheckFailure(str(exc)) from exc

        client, http_client = open_stripe_client(api_key, self._stripe.http_timeout_seconds)
        try:
            return self._roundtrip(client, api_key)
        finally:
            _close_http_client(http_client)

    def _roundtrip(self, client: stripe.StripeClient, api_key: str) -> str:
        created = self._create(client, api_key)
        _ensure_test_mode(created, "PaymentIntent")
        payment_id = _require_id(created, "PaymentIntent")
        confirmed = self._confirm(client, payment_id, api_key)
        _ensure_test_mode(confirmed, "PaymentIntent")
        confirmed_id = _require_id(confirmed, "PaymentIntent")
        if getattr(confirmed, "status", None) != "succeeded":
            status = getattr(confirmed, "status", None)
            raise CheckFailure(f"PaymentIntent {confirmed_id} did not succeed (status: {status}).")

        deadline = self._clock.monotonic() + self._stripe.timeout_seconds
        created_gte = int(self._now()) - CREATED_LOOKBACK_SECONDS
        event_id = self._wait_for_event(client, confirmed_id, created_gte, deadline, api_key)
        target = self._target_endpoint(client, api_key)
        event = self._wait_until_delivered(
            client, event_id, confirmed_id, deadline, api_key, target
        )
        if self._catalog is not None:
            self._catalog.payment_intent_id = confirmed_id
            self._catalog.event_id = event.id
            self._catalog.event_payload = dump_event(event)
        if target is None:
            delivery = "pending_webhooks=0"
        else:
            delivery = f"endpoint {target} delivery succeeded"
        return (
            f"PaymentIntent {confirmed_id} succeeded; "
            f"event {event.id} with {delivery} (run_id={self._run_id})."
        )

    def _create(self, client: stripe.StripeClient, api_key: str) -> Any:
        try:
            return client.v1.payment_intents.create(
                {
                    "amount": self._stripe.amount,
                    "currency": self._stripe.currency,
                    "payment_method": PAYMENT_METHOD,
                    "automatic_payment_methods": {
                        "enabled": True,
                        "allow_redirects": "never",
                    },
                    "metadata": {
                        "payment_canary": "payment-canary",
                        "check": CHECK_NAME,
                        "run_id": self._run_id,
                    },
                },
                {"idempotency_key": f"{self._run_id}:create"},
            )
        except stripe.StripeError as exc:
            raise CheckFailure(
                "Stripe error while creating the PaymentIntent: "
                + public_stripe_error(exc, api_key)
            ) from exc

    def _confirm(self, client: stripe.StripeClient, payment_id: str, api_key: str) -> Any:
        try:
            return client.v1.payment_intents.confirm(
                payment_id,
                {"payment_method": PAYMENT_METHOD},
                {"idempotency_key": f"{self._run_id}:confirm"},
            )
        except stripe.StripeError as exc:
            raise CheckFailure(
                f"Stripe error while confirming PaymentIntent {payment_id}: "
                + public_stripe_error(exc, api_key)
            ) from exc

    def _wait_for_event(
        self,
        client: stripe.StripeClient,
        payment_id: str,
        created_gte: int,
        deadline: float,
        api_key: str,
    ) -> str:
        while True:
            found = self._find_event(client, payment_id, created_gte, api_key)
            if found is not None:
                _ensure_test_mode(found, "Event")
                return _require_id(found, "Event")
            if not self._wait(deadline):
                raise CheckFailure(
                    f"Event {EVENT_TYPE} for {payment_id} did not appear "
                    f"within {self._stripe.timeout_seconds:g}s."
                )

    def _target_endpoint(self, client: stripe.StripeClient, api_key: str) -> str | None:
        """Return an endpoint id only when delivery must be judged per endpoint."""
        if not self._webhook_url:
            return None
        endpoints = self._list_endpoints(client, api_key)
        enabled = [item for item in endpoints if getattr(item, "status", None) == "enabled"]
        matches = [
            item
            for item in enabled
            if same_webhook_url(str(getattr(item, "url", "")), self._webhook_url)
        ]
        if len(matches) > 1:
            raise CheckFailure("WEBHOOK_URL matches more than one enabled webhook endpoint.")
        if len(matches) == 1 and len(enabled) > 1:
            return _require_id(matches[0], "Webhook endpoint")
        return None

    def _wait_until_delivered(
        self,
        client: stripe.StripeClient,
        event_id: str,
        payment_id: str,
        deadline: float,
        api_key: str,
        endpoint_id: str | None,
    ) -> Any:
        while True:
            event = self._retrieve_event(
                client,
                event_id,
                api_key,
                targeted=endpoint_id is not None,
            )
            _ensure_test_mode(event, "Event")
            if endpoint_id is None:
                if _pending_webhooks(event) == 0:
                    return event
            else:
                status = endpoint_delivery_status(event, endpoint_id)
                if status == "succeeded":
                    return event
                if status == "failed":
                    raise CheckFailure(
                        f"Webhook endpoint {endpoint_id} delivery for event {event_id} failed."
                    )
            if not self._wait(deadline):
                return self._delivery_timeout(event, event_id, payment_id, endpoint_id)

    def _delivery_timeout(
        self,
        event: Any,
        event_id: str,
        payment_id: str,
        endpoint_id: str | None,
    ) -> Any:
        pending = _pending_webhooks(event)
        if endpoint_id is None:
            raise CheckFailure(
                f"Timeout of {self._stripe.timeout_seconds:g}s with "
                f"pending_webhooks={pending} for event {event_id} "
                f"(PaymentIntent {payment_id})."
            )
        status = endpoint_delivery_status(event, endpoint_id)
        if status is None:
            raise CheckFailure(
                f"Timeout of {self._stripe.timeout_seconds:g}s for event {event_id}. "
                f"WEBHOOK_URL matches endpoint {endpoint_id}, other endpoints exist, "
                "and the event did not include webhook_deliveries. "
                "pending_webhooks was not used."
            )
        raise CheckFailure(
            f"Timeout of {self._stripe.timeout_seconds:g}s for event {event_id}. "
            f"Endpoint {endpoint_id} delivery status is {status}."
        )

    def _find_event(
        self,
        client: stripe.StripeClient,
        payment_id: str,
        created_gte: int,
        api_key: str,
    ) -> Any | None:
        starting_after: str | None = None
        for _ in range(MAX_EVENT_PAGES):
            params: dict[str, Any] = {
                "type": EVENT_TYPE,
                "limit": 100,
                "created": {"gte": created_gte},
            }
            if starting_after is not None:
                params["starting_after"] = starting_after
            page = self._list_events(client, params, api_key)
            data = list(getattr(page, "data", []) or [])
            for event in data:
                if getattr(event, "type", None) != EVENT_TYPE:
                    continue
                if _payment_intent_id(event) == payment_id:
                    return event
            if not data or not getattr(page, "has_more", False):
                return None
            last_id = getattr(data[-1], "id", None)
            if not isinstance(last_id, str) or not last_id:
                return None
            starting_after = last_id
        return None

    def _list_events(
        self,
        client: stripe.StripeClient,
        params: dict[str, Any],
        api_key: str,
    ) -> Any:
        try:
            return client.v1.events.list(params)
        except stripe.StripeError as exc:
            raise CheckFailure(
                "Stripe error while listing events: " + public_stripe_error(exc, api_key)
            ) from exc

    def _list_endpoints(self, client: stripe.StripeClient, api_key: str) -> list[Any]:
        collected: list[Any] = []
        starting_after: str | None = None
        for _ in range(MAX_EVENT_PAGES):
            params: dict[str, Any] = {"limit": 100}
            if starting_after is not None:
                params["starting_after"] = starting_after
            try:
                page = client.v1.webhook_endpoints.list(params)
            except stripe.StripeError as exc:
                raise CheckFailure(
                    "Stripe error while listing webhook endpoints: "
                    + public_stripe_error(exc, api_key)
                ) from exc
            data = list(getattr(page, "data", []) or [])
            collected.extend(data)
            if not data or not getattr(page, "has_more", False):
                return collected
            last_id = getattr(data[-1], "id", None)
            if not isinstance(last_id, str) or not last_id:
                return collected
            starting_after = last_id
        return collected

    def _retrieve_event(
        self,
        client: stripe.StripeClient,
        event_id: str,
        api_key: str,
        *,
        targeted: bool,
    ) -> Any:
        params = {"expand": ["webhook_deliveries"]} if targeted else None
        try:
            return client.v1.events.retrieve(event_id, params)
        except stripe.StripeError as exc:
            raise CheckFailure(
                f"Stripe error while retrieving event {event_id}: "
                + public_stripe_error(exc, api_key)
            ) from exc

    def _wait(self, deadline: float) -> bool:
        remaining = deadline - self._clock.monotonic()
        if remaining <= 0:
            return False
        self._clock.sleep(min(self._stripe.poll_interval_seconds, remaining))
        return True


def _close_http_client(http_client: Any) -> None:
    http_client.close()
    close_async = getattr(http_client, "close_async", None)
    if close_async is None:
        return
    try:
        asyncio.run(close_async())
    except RuntimeError:
        return


def _ensure_test_mode(obj: Any, kind: str) -> None:
    if getattr(obj, "livemode", None) is True:
        identifier = getattr(obj, "id", "")
        raise CheckFailure(f"{kind} {identifier} is livemode. payment-canary stopped.")


def _require_id(obj: Any, kind: str) -> str:
    value = getattr(obj, "id", None)
    if not isinstance(value, str) or not value:
        raise CheckFailure(f"{kind} has no id in the Stripe response.")
    return value


def _payment_intent_id(event: Any) -> str | None:
    data = getattr(event, "data", None)
    obj = getattr(data, "object", None)
    value = getattr(obj, "id", None)
    if isinstance(value, str):
        return value
    return None


def _pending_webhooks(event: Any) -> int:
    value = getattr(event, "pending_webhooks", None)
    if isinstance(value, bool) or not isinstance(value, int):
        identifier = getattr(event, "id", "")
        raise CheckFailure(f"Event {identifier} did not include a numeric pending_webhooks.")
    return value
