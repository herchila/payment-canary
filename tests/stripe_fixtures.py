"""Respuestas mínimas de la API de Stripe para los tests. No hay claves reales."""

import re
from collections.abc import Callable

import httpx
import respx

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


def install(
    *,
    created_status: str = "requires_confirmation",
    confirmed_status: str = "succeeded",
    events_callback: EventsCallback | None = None,
    retrieve_callback: EventsCallback | None = None,
    livemode: bool = False,
    payment_id: str = "pi_test_123",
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

    def _events(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=event_list(event(payment_id=payment_id, pending_webhooks=1)),
        )

    def _retrieve(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=event(payment_id=payment_id, pending_webhooks=0))

    respx.get(url__regex=rf"{_HOST}/v1/events(\?|$)").mock(side_effect=events_callback or _events)
    respx.get(url__regex=rf"{_HOST}/v1/events/evt_[^/?]+").mock(
        side_effect=retrieve_callback or _retrieve
    )
