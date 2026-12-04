"""Reference receiver: signature, dedup, ordering, and STATE_URL."""

import json
import time

from fastapi.testclient import TestClient

from payment_canary.events import build_payment_intent_event
from payment_canary.webhooks import sign_webhook_payload
from receiver.app import create_app

SECRET = "whsec_test_secret_value_123456"
TOKEN = "state-token-value-123456"


def _client(*, token: str = "") -> TestClient:
    return TestClient(create_app(webhook_secret=SECRET, state_token=token))


def _post(client: TestClient, payload: str, *, secret: str = SECRET, timestamp: int | None = None):
    signed_at = int(time.time()) if timestamp is None else timestamp
    header = sign_webhook_payload(payload, secret, signed_at)
    return client.post(
        "/stripe/webhook",
        content=payload,
        headers={"Stripe-Signature": header, "Content-Type": "application/json"},
    )


def test_duplicate_event_keeps_count_at_one() -> None:
    client = _client()
    payload = build_payment_intent_event(
        event_id="evt_one",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_one",
        status="succeeded",
        created=100,
    )
    assert _post(client, payload).status_code == 200
    assert _post(client, payload).status_code == 200
    state = client.get("/state", params={"provider": "stripe", "ref": "pi_one"})
    assert state.status_code == 200
    body = state.json()
    assert body["status"] == "succeeded"
    assert body["count"] == 1
    assert body["event_ids"] == ["evt_one"]
    assert body["updated_at"].endswith("Z")
    assert SECRET not in state.text


def test_older_event_does_not_replace_a_newer_status() -> None:
    client = _client()
    succeeded = build_payment_intent_event(
        event_id="evt_ok",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_order",
        status="succeeded",
        created=200,
    )
    created = build_payment_intent_event(
        event_id="evt_created",
        event_type="payment_intent.created",
        payment_intent_id="pi_order",
        status="requires_payment_method",
        created=100,
    )
    assert _post(client, succeeded).status_code == 200
    assert _post(client, created).status_code == 200
    body = client.get("/state", params={"provider": "stripe", "ref": "pi_order"}).json()
    assert body["status"] == "succeeded"
    assert body["count"] == 2
    assert body["event_ids"] == ["evt_ok", "evt_created"]


def test_later_succeeded_event_replaces_created() -> None:
    client = _client()
    created = build_payment_intent_event(
        event_id="evt_created",
        event_type="payment_intent.created",
        payment_intent_id="pi_forward",
        status="requires_payment_method",
        created=100,
    )
    succeeded = build_payment_intent_event(
        event_id="evt_ok",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_forward",
        status="succeeded",
        created=101,
    )
    assert _post(client, created).status_code == 200
    assert _post(client, succeeded).status_code == 200
    body = client.get("/state", params={"provider": "stripe", "ref": "pi_forward"}).json()
    assert body["status"] == "succeeded"
    assert body["count"] == 2


def test_bad_signature_is_rejected_and_stores_nothing() -> None:
    client = _client()
    payload = build_payment_intent_event(
        event_id="evt_bad",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_bad",
        status="succeeded",
        created=100,
    )
    rejected = _post(client, payload, secret="whsec_other_secret_value_123")
    assert rejected.status_code == 400
    assert "rejected" in rejected.text
    assert "whsec_" not in rejected.text
    missing = client.get("/state", params={"provider": "stripe", "ref": "pi_bad"})
    assert missing.status_code == 404


def test_state_requires_the_bearer_token_when_configured() -> None:
    client = _client(token=TOKEN)
    payload = build_payment_intent_event(
        event_id="evt_auth",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_auth",
        status="succeeded",
        created=100,
    )
    assert _post(client, payload).status_code == 200
    assert client.get("/state", params={"provider": "stripe", "ref": "pi_auth"}).status_code == 401
    wrong = client.get(
        "/state",
        params={"provider": "stripe", "ref": "pi_auth"},
        headers={"Authorization": "Bearer nope"},
    )
    assert wrong.status_code == 401
    assert TOKEN not in wrong.text
    ok = client.get(
        "/state",
        params={"provider": "stripe", "ref": "pi_auth"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert ok.status_code == 200
    assert ok.json()["count"] == 1
    assert TOKEN not in ok.text


def test_health_and_unsigned_body() -> None:
    client = _client()
    assert client.get("/health").json() == {"ok": True}
    unsigned = client.post("/stripe/webhook", content=json.dumps({"id": "evt"}))
    assert unsigned.status_code == 400
