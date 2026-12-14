"""Verify the lab receiver, not a real app."""

import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from payment_canary.checks.base import CheckFailure
from payment_canary.events import build_payment_intent_event
from payment_canary.state import PaymentState, require_idempotent_replay
from payment_canary.webhooks import sign_webhook_payload
from receiver.app import business_effect_applied, create_app, create_app_from_env

pytestmark = pytest.mark.lab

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


def test_lab_receiver_dedup_on_applies_once() -> None:
    """Verify the lab receiver, not a real app."""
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
    assert body["deliveries"] == 2
    assert body["applied"] == 1
    assert "count" not in body
    assert "event_ids" not in body
    assert body["updated_at"].endswith("Z")
    assert SECRET not in state.text


def test_older_event_does_not_replace_a_newer_status() -> None:
    """Verify the lab receiver, not a real app."""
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
    assert body["deliveries"] == 2
    assert body["applied"] == 1


def test_later_succeeded_event_replaces_created() -> None:
    """Verify the lab receiver, not a real app."""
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
    assert body["deliveries"] == 2
    assert body["applied"] == 2


def test_bad_signature_is_rejected_and_stores_nothing() -> None:
    """Verify the lab receiver, not a real app."""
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


def test_state_requires_the_bearer_token_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the lab receiver, not a real app. A wrong token is 401."""
    compared: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        compared.append((left, right))
        return real(left, right)

    monkeypatch.setattr("receiver.app.hmac.compare_digest", spy)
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
    assert ok.json()["applied"] == 1
    assert TOKEN not in ok.text
    expected = f"Bearer {TOKEN}".encode()
    assert (b"Bearer nope", expected) in compared
    assert (expected, expected) in compared


def test_replay_of_an_already_delivered_event_is_ok() -> None:
    """Verify the lab receiver, not a real app.

    The event is delivered once before the two replay posts. Dedup does not
    apply the succeeded effect again, so deliveries increase and applied stays.
    The replay check passes.
    """
    client = _client()
    payload = build_payment_intent_event(
        event_id="evt_once",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_once",
        status="succeeded",
        created=100,
    )
    assert _post(client, payload).status_code == 200
    before = client.get("/state", params={"provider": "stripe", "ref": "pi_once"}).json()
    assert before["status"] == "succeeded"
    assert before["deliveries"] == 1
    assert before["applied"] == 1
    assert not business_effect_applied(
        dedup=True,
        stored_status="succeeded",
        status="succeeded",
        stored_order=(100, 2),
        order=(100, 2),
    )
    assert _post(client, payload).status_code == 200
    assert _post(client, payload).status_code == 200
    after = client.get("/state", params={"provider": "stripe", "ref": "pi_once"}).json()
    require_idempotent_replay(_state(before), _state(after))
    assert after["deliveries"] == 3
    assert after["applied"] == 1
    assert after["status"] == "succeeded"


def test_replay_of_an_already_delivered_event_fails_when_dedup_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the lab receiver, not a real app. Dedup off re-applies the same event."""
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("STATE_TOKEN", "")
    monkeypatch.setenv("RECEIVER_DEDUP", "0")
    client = TestClient(create_app_from_env())
    payload = build_payment_intent_event(
        event_id="evt_once",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_once",
        status="succeeded",
        created=100,
    )
    assert _post(client, payload).status_code == 200
    before = client.get("/state", params={"provider": "stripe", "ref": "pi_once"}).json()
    assert before["status"] == "succeeded"
    assert before["applied"] == 1
    assert _post(client, payload).status_code == 200
    assert _post(client, payload).status_code == 200
    after = client.get("/state", params={"provider": "stripe", "ref": "pi_once"}).json()
    assert after["status"] == "succeeded"
    assert after["applied"] - before["applied"] >= 2
    with pytest.raises(CheckFailure, match="applied increased by 2"):
        require_idempotent_replay(_state(before), _state(after))


def test_same_status_succeeded_replay_fails_when_dedup_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the lab receiver, not a real app.

    The payment is already `succeeded`. Dedup off applies that effect again
    on the same webhook. `status` stays `succeeded` and `applied` increases.
    Across the two replay posts the check fails. A counter that moves only
    when `status` changes would leave `applied` at 1 and the check would pass.
    """
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("STATE_TOKEN", "")
    monkeypatch.setenv("RECEIVER_DEDUP", "0")
    client = TestClient(create_app_from_env())
    payload = build_payment_intent_event(
        event_id="evt_same",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_same_bug",
        status="succeeded",
        created=100,
    )
    assert _post(client, payload).status_code == 200
    stored = client.get("/state", params={"provider": "stripe", "ref": "pi_same_bug"}).json()
    assert stored["status"] == "succeeded"
    assert stored["applied"] == 1
    assert business_effect_applied(
        dedup=False,
        stored_status="succeeded",
        status="succeeded",
        stored_order=(100, 2),
        order=(100, 2),
    )
    before = stored
    assert _post(client, payload).status_code == 200
    mid = client.get("/state", params={"provider": "stripe", "ref": "pi_same_bug"}).json()
    assert mid["status"] == "succeeded"
    assert mid["applied"] == before["applied"] + 1
    assert _post(client, payload).status_code == 200
    after = client.get("/state", params={"provider": "stripe", "ref": "pi_same_bug"}).json()
    assert after["status"] == "succeeded"
    assert after["deliveries"] == before["deliveries"] + 2
    assert after["applied"] >= before["applied"] + 2
    with pytest.raises(CheckFailure, match="applied increased by 2"):
        require_idempotent_replay(_state(before), _state(after))


def test_newer_succeeded_event_does_not_apply_again_when_dedup_is_on() -> None:
    """Verify the lab receiver, not a real app.

    A newer event with the same status does not run the effect again when
    dedup is on. The handler is idempotent on that outcome.
    """
    client = _client()
    first = build_payment_intent_event(
        event_id="evt_a",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_same",
        status="succeeded",
        created=100,
    )
    later = build_payment_intent_event(
        event_id="evt_b",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_same",
        status="succeeded",
        created=200,
    )
    assert _post(client, first).status_code == 200
    assert _post(client, later).status_code == 200
    body = client.get("/state", params={"provider": "stripe", "ref": "pi_same"}).json()
    assert body["deliveries"] == 2
    assert body["applied"] == 1
    assert body["status"] == "succeeded"


def _state(body: dict) -> PaymentState:
    return PaymentState(
        status=body["status"],
        deliveries=body["deliveries"],
        applied=body["applied"],
        updated_at=body["updated_at"],
    )


def test_lab_receiver_dedup_off_applies_every_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the lab receiver, not a real app. RECEIVER_DEDUP=0 applies a replay twice."""
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("STATE_TOKEN", "")
    monkeypatch.setenv("RECEIVER_DEDUP", "0")
    client = TestClient(create_app_from_env())
    payload = build_payment_intent_event(
        event_id="evt_bug",
        event_type="payment_intent.succeeded",
        payment_intent_id="pi_bug",
        status="succeeded",
        created=100,
    )
    assert _post(client, payload).status_code == 200
    first = client.get("/state", params={"provider": "stripe", "ref": "pi_bug"}).json()
    assert first["status"] == "succeeded"
    assert first["applied"] == 1
    assert _post(client, payload).status_code == 200
    body = client.get("/state", params={"provider": "stripe", "ref": "pi_bug"}).json()
    assert body["status"] == "succeeded"
    assert body["deliveries"] == 2
    assert body["applied"] == 2


def test_health_and_unsigned_body() -> None:
    """Verify the lab receiver, not a real app."""
    client = _client()
    assert client.get("/health").json() == {"ok": True}
    unsigned = client.post("/stripe/webhook", content=json.dumps({"id": "evt"}))
    assert unsigned.status_code == 400
