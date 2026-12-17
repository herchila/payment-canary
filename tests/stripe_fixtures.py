"""Minimal Stripe API responses for tests. There are no real keys."""

import re
import time
from collections.abc import Callable

import httpx
import respx
import stripe

SK_TEST = "sk_test_512345678901234567890abc"
RK_TEST = "rk_test_512345678901234567890abc"
SK_LIVE = "sk_live_512345678901234567890abc"
RK_LIVE = "rk_live_512345678901234567890abc"

API = "https://api.stripe.com"
_HOST = re.escape(API)
EventsCallback = Callable[[httpx.Request], httpx.Response]


def payment_intent(
    payment_id: str = "pi_test_123",
    *,
    status: str = "requires_confirmation",
    livemode: bool = False,
) -> dict:
    return {
        "id": payment_id,
        "object": "payment_intent",
        "amount": 50,
        "currency": "usd",
        "status": status,
        "livemode": livemode,
        "metadata": {},
    }


def event(
    event_id: str = "evt_test_123",
    *,
    payment_id: str = "pi_test_123",
    pending_webhooks: int = 0,
    livemode: bool = False,
) -> dict:
    return {
        "id": event_id,
        "object": "event",
        "api_version": "2026-11-18.endive",
        "created": 1_700_000_000,
        "type": "payment_intent.succeeded",
        "livemode": livemode,
        "pending_webhooks": pending_webhooks,
        "request": {"id": "req_test_123", "idempotency_key": "run-test-1:confirm"},
        "data": {
            "object": {
                "id": payment_id,
                "object": "payment_intent",
                "status": "succeeded",
            }
        },
    }


def event_list(*events: dict, has_more: bool = False) -> dict:
    return {
        "object": "list",
        "data": list(events),
        "has_more": has_more,
        "url": "/v1/events",
    }


def webhook_endpoint(
    endpoint_id: str = "we_test_123",
    *,
    url: str = "https://webhook.test/stripe",
    api_version: str | None = "2026-11-18.endive",
    status: str = "enabled",
    livemode: bool = False,
) -> dict:
    return {
        "id": endpoint_id,
        "object": "webhook_endpoint",
        "api_version": api_version,
        "url": url,
        "status": status,
        "livemode": livemode,
        "enabled_events": ["*"],
    }


def webhook_endpoint_list(*endpoints: dict, has_more: bool = False) -> dict:
    return {
        "object": "list",
        "data": list(endpoints),
        "has_more": has_more,
        "url": "/v1/webhook_endpoints",
    }


def mock_webhook_signature_gate(url: str, secret: str, *, ok_status: int = 204) -> None:
    """2xx only for a fresh signature of `secret`. Other posts are HTTP 400."""

    def _respond(request: httpx.Request) -> httpx.Response:
        header = request.headers.get("Stripe-Signature", "")
        try:
            fresh = int(header.split(",", 1)[0][2:]) >= int(time.time()) - 300
            stripe.WebhookSignature.verify_header(
                request.content.decode(), header, secret, tolerance=None
            )
        except (ValueError, stripe.SignatureVerificationError):
            fresh = False
        return httpx.Response(ok_status if header and fresh else 400)

    respx.post(url).mock(side_effect=_respond)


def install(
    *,
    created_status: str = "requires_confirmation",
    confirmed_status: str = "succeeded",
    events_callback: EventsCallback | None = None,
    retrieve_callback: EventsCallback | None = None,
    livemode: bool = False,
    payment_id: str = "pi_test_123",
    endpoints: list[dict] | None = None,
) -> None:
    respx.post(f"{API}/v1/payment_intents").mock(
        return_value=httpx.Response(
            200,
            json=payment_intent(payment_id, status=created_status, livemode=livemode),
        )
    )
    respx.post(url__regex=rf"{_HOST}/v1/payment_intents/[^/]+/confirm$").mock(
        return_value=httpx.Response(
            200,
            json=payment_intent(payment_id, status=confirmed_status, livemode=livemode),
        )
    )

    def _events(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("delivery_success") == "false":
            return httpx.Response(200, json=event_list())
        if events_callback is not None:
            return events_callback(request)
        return httpx.Response(
            200,
            json=event_list(event(payment_id=payment_id, pending_webhooks=1)),
        )

    def _retrieve(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=event(payment_id=payment_id, pending_webhooks=0))

    respx.get(url__regex=rf"{_HOST}/v1/events(\?|$)").mock(side_effect=_events)
    listed = endpoints if endpoints is not None else [webhook_endpoint()]
    respx.get(url__regex=rf"{_HOST}/v1/webhook_endpoints(\?|$)").mock(
        return_value=httpx.Response(200, json=webhook_endpoint_list(*listed))
    )
    respx.get(url__regex=rf"{_HOST}/v1/events/evt_[^/?]+").mock(
        side_effect=retrieve_callback or _retrieve
    )
