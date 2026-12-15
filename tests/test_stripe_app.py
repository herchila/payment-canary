"""Tests for examples/stripe-app. They do not call Stripe."""

import importlib.util
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SECRET = "whsec_example_app_secret_value"
TOKEN = "example-state-token"
SK_TEST = "sk_test_512345678901234567890abc"
SK_LIVE = "sk_live_512345678901234567890abc"

_PATH = Path(__file__).resolve().parents[1] / "examples" / "stripe-app" / "app.py"
_spec = importlib.util.spec_from_file_location("stripe_example_app", _PATH)
assert _spec is not None and _spec.loader is not None
stripe_app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stripe_app)


def _client(tmp_path: Path, *, dedup_disabled: bool = False, api_key: str = "", creator=None):
    app = stripe_app.create_app(
        db_path=str(tmp_path / "app.sqlite3"),
        webhook_secret=SECRET,
        state_token=TOKEN,
        dedup_disabled=dedup_disabled,
        api_key=api_key,
        payment_creator=creator,
    )
    return TestClient(app)


def _payload(
    event_id: str = "evt_app",
    *,
    status: str = "succeeded",
    livemode: bool = False,
    created: int = 1_700_000_000,
    event_type: str = "payment_intent.succeeded",
) -> str:
    return json.dumps(
        {
            "id": event_id,
            "object": "event",
            "type": event_type,
            "created": created,
            "livemode": livemode,
            "data": {
                "object": {"id": "pi_app", "object": "payment_intent", "status": status},
            },
        },
        separators=(",", ":"),
    )


def _post(client: TestClient, payload: str, *, secret: str = SECRET):
    # cli first: importing webhooks before the package finishes initializing cycles.
    import payment_canary.cli  # noqa: F401
    from payment_canary.webhooks import sign_webhook_payload

    assert payment_canary.cli.app
    signature = sign_webhook_payload(payload, secret, int(time.time()))
    return client.post(
        "/webhooks/stripe",
        content=payload.encode(),
        headers={"Stripe-Signature": signature, "Content-Type": "application/json"},
    )


def _state(client: TestClient, token: str = TOKEN):
    return client.get(
        "/state",
        params={"provider": "stripe", "ref": "pi_app"},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_one_payment_is_applied_once(tmp_path: Path) -> None:
    client = _client(tmp_path)
    payload = _payload()
    assert _post(client, payload).status_code == 200
    assert _post(client, payload).status_code == 200
    other = _payload("evt_other")
    assert _post(client, other).status_code == 200
    body = _state(client).json()
    assert body["status"] == "succeeded"
    assert body["deliveries"] == 3
    assert body["applied"] == 1
    assert body["updated_at"]


def test_stale_created_keeps_succeeded_and_does_not_apply(tmp_path: Path) -> None:
    client = _client(tmp_path)
    succeeded = _payload("evt_ok", status="succeeded", created=1_700_000_002)
    stale = _payload(
        "evt_created",
        status="requires_payment_method",
        created=1_700_000_001,
        event_type="payment_intent.created",
    )
    assert _post(client, succeeded).status_code == 200
    assert _post(client, stale).status_code == 200
    body = _state(client).json()
    assert body["status"] == "succeeded"
    assert body["applied"] == 1
    assert body["deliveries"] == 2


def test_later_created_event_does_not_regress_succeeded(tmp_path: Path) -> None:
    """Fails on last-write-wins: status would be requires_payment_method and applied 2."""
    client = _client(tmp_path)
    succeeded = _payload("evt_ok", status="succeeded", created=1_700_000_001)
    later = _payload(
        "evt_created",
        status="requires_payment_method",
        created=1_700_000_050,
        event_type="payment_intent.created",
    )
    assert _post(client, succeeded).status_code == 200
    assert _post(client, later).status_code == 200
    body = _state(client).json()
    assert body["status"] == "succeeded"
    assert body["applied"] == 1
    assert body["deliveries"] == 2


def test_dedup_disabled_still_ignores_a_stale_event(tmp_path: Path) -> None:
    client = _client(tmp_path, dedup_disabled=True)
    first = _payload("evt_ok", created=20)
    again = _payload("evt_again", created=20)
    stale = _payload(
        "evt_old",
        status="requires_payment_method",
        created=10,
        event_type="payment_intent.created",
    )
    assert _post(client, first).status_code == 200
    assert _post(client, again).status_code == 200
    assert _post(client, stale).status_code == 200
    body = _state(client).json()
    assert body["status"] == "succeeded"
    assert body["applied"] == 2
    assert body["deliveries"] == 3


def test_dedup_disabled_detects_double_processing(tmp_path: Path) -> None:
    """Fails if dedup stays on: the same payment would stay at applied 1."""
    client = _client(tmp_path, dedup_disabled=True)
    payload = _payload()
    assert _post(client, payload).status_code == 200
    assert _post(client, payload).status_code == 200
    body = _state(client).json()
    assert body["deliveries"] == 2
    assert body["applied"] == 2
    assert body["status"] == "succeeded"


def test_bad_signature_is_rejected_and_stores_nothing(tmp_path: Path) -> None:
    client = _client(tmp_path)
    response = _post(client, _payload(), secret="whsec_wrong_secret_value_xxx")
    assert response.status_code == 400
    assert "whsec_" not in response.text
    assert _state(client).status_code == 404


def test_state_requires_the_bearer_token(tmp_path: Path) -> None:
    client = _client(tmp_path)
    assert _post(client, _payload()).status_code == 200
    missing = client.get("/state", params={"provider": "stripe", "ref": "pi_app"})
    wrong = _state(client, token="not-the-token")
    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert TOKEN not in missing.text
    assert TOKEN not in wrong.text
    assert _state(client).status_code == 200


def test_live_key_is_rejected_before_the_creator(tmp_path: Path) -> None:
    def creator(_key: str) -> str:
        raise AssertionError("creator was called")

    client = _client(tmp_path, api_key=SK_LIVE, creator=creator)
    response = client.post("/payments")
    assert response.status_code == 400
    assert "sk_live_" in response.text
    assert SK_LIVE not in response.text


def test_create_payment_returns_the_test_id(tmp_path: Path) -> None:
    seen: list[str] = []

    def creator(key: str) -> str:
        seen.append(key)
        return "pi_created"

    client = _client(tmp_path, api_key=SK_TEST, creator=creator)
    response = client.post("/payments")
    assert response.status_code == 200
    assert response.json() == {"id": "pi_created"}
    assert seen == [SK_TEST]


def test_livemode_event_is_rejected(tmp_path: Path) -> None:
    client = _client(tmp_path)
    response = _post(client, _payload(livemode=True))
    assert response.status_code == 400
    assert _state(client).status_code == 404


def test_dedup_switch_comes_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEDUP_DISABLED", "1")
    monkeypatch.setenv("STRIPE_APP_DB", str(tmp_path / "env.sqlite3"))
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("STATE_TOKEN", TOKEN)
    monkeypatch.setenv("STRIPE_API_KEY", "")
    client = TestClient(stripe_app.create_app_from_env())
    payload = _payload()
    assert _post(client, payload).status_code == 200
    assert _post(client, payload).status_code == 200
    assert _state(client).json()["applied"] == 2
