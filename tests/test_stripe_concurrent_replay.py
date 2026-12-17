"""Concurrent duplicate delivery. HTTP is mocked, except the example-app race."""

import socket
import threading
import time
from pathlib import Path

import httpx
import respx
import stripe
import uvicorn

from payment_canary.catalog import RunCatalog
from payment_canary.checks.stripe_concurrent_replay import StripeConcurrentReplayCheck
from payment_canary.checks.stripe_replay import StripeReplayCheck
from payment_canary.config import Settings
from payment_canary.events import build_payment_intent_event
from tests.stripe_fixtures import SK_TEST
from tests.test_stripe_app import SECRET, TOKEN, stripe_app

WEBHOOK_URL = "https://webhook.test/stripe"
STATE_URL = "https://state.test/payments"
PAYLOAD = build_payment_intent_event(
    event_id="evt_concurrent",
    event_type="payment_intent.succeeded",
    payment_intent_id="pi_concurrent",
    status="succeeded",
    created=1_700_000_000,
)
CATALOG = RunCatalog(event_payload=PAYLOAD)


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "WEBHOOK_URL": WEBHOOK_URL,
        "STRIPE_WEBHOOK_SECRET": SECRET,
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def _state(deliveries: int, applied: int) -> dict[str, object]:
    return {"status": "succeeded", "deliveries": deliveries, "applied": applied, "updated_at": "t"}


def _run(settings: Settings, before: dict[str, object] | None, after: dict[str, object] | None):
    step = {"n": 0}

    def respond(_request: httpx.Request) -> httpx.Response:
        step["n"] += 1
        body = before if step["n"] == 1 else after
        return httpx.Response(404 if body is None else 200, json=body or {"unused": True})

    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        if settings.webhook.state_url:
            respx.get(STATE_URL).mock(side_effect=respond)
        result = StripeConcurrentReplayCheck(settings, catalog=CATALOG).run()
        posts = [call.request for call in respx.calls if call.request.method == "POST"]
    return result, posts


def test_mocked_burst_passes_fails_and_skips_without_crashing() -> None:
    ok, posts = _run(_settings(STATE_URL=STATE_URL), None, _state(3, 1))
    assert ok.ok is True and len(posts) == 3 and len({post.content for post in posts}) == 1
    assert len({post.headers["Stripe-Signature"] for post in posts}) == 1
    assert stripe.WebhookSignature.verify_header(
        posts[0].content.decode(), posts[0].headers["Stripe-Signature"], SECRET, tolerance=None
    )
    assert SECRET not in ok.detail and "v1=" not in ok.detail
    assert "applied increased by 1" in ok.detail
    again, _ = _run(_settings(STATE_URL=STATE_URL), _state(1, 1), _state(4, 1))
    assert again.ok is True and "applied increased by 0" in again.detail
    raced, _ = _run(_settings(STATE_URL=STATE_URL), None, _state(3, 3))
    assert (
        raced.ok is False and raced.unverified is False and "applied increased by 3" in raced.detail
    )
    assert "Duplicate processing" in raced.detail and "applied=3" in raced.detail
    assert "Lost event" not in raced.detail
    _assert_no_secrets(raced.detail)
    lost, _ = _run(_settings(STATE_URL=STATE_URL), None, _state(3, 0))
    assert lost.ok is False and "applied is 0" in lost.detail and "expected 1" in lost.detail
    assert "Lost event" in lost.detail and "Duplicate processing" not in lost.detail
    _assert_no_secrets(lost.detail)
    missing, sent = _run(_settings(), None, None)
    assert (
        missing.unverified is True
        and len(sent) == 3
        and "idempotency is unverified" in missing.detail
    )
    bare = StripeConcurrentReplayCheck(_settings(STRIPE_WEBHOOK_SECRET=""), catalog=CATALOG).run()
    assert bare.ok is False and bare.unverified is False
    assert "STRIPE_WEBHOOK_SECRET is empty" in bare.detail and SECRET not in bare.detail


def test_racy_handler_fails_concurrent_replay_and_passes_sequential(tmp_path: Path) -> None:
    sequential = _against(tmp_path / "seq.sqlite3", race=True, check=StripeReplayCheck)
    assert sequential.ok is True and "applied increased by 1" in sequential.detail
    burst = _against(tmp_path / "race.sqlite3", race=True, check=StripeConcurrentReplayCheck)
    increased = int(burst.detail.split("applied increased by ", 1)[1].split(" ", 1)[0])
    assert burst.ok is False and burst.unverified is False and increased >= 2
    assert "Duplicate processing" in burst.detail and "Lost event" not in burst.detail
    _assert_no_secrets(burst.detail)


def test_atomic_handler_passes_concurrent_replay(tmp_path: Path) -> None:
    result = _against(tmp_path / "ok.sqlite3", race=False, check=StripeConcurrentReplayCheck)
    assert result.ok is True and "deliveries increased by 3" in result.detail
    assert "applied increased by 1" in result.detail


def _assert_no_secrets(detail: str) -> None:
    assert SECRET not in detail
    assert TOKEN not in detail
    assert "STRIPE_WEBHOOK_SECRET" not in detail
    assert "STATE_TOKEN" not in detail
    assert "v1=" not in detail


def _against(db: Path, *, race: bool, check: type):
    app = stripe_app.create_app(
        db_path=str(db), webhook_secret=SECRET, state_token=TOKEN, race_check_then_insert=race
    )
    server, base, thread = _serve(app)
    try:
        return check(
            _settings(
                WEBHOOK_URL=f"{base}/webhooks/stripe",
                STATE_URL=f"{base}/state",
                STATE_TOKEN=TOKEN,
                PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS="10",
            ),
            catalog=CATALOG,
        ).run()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def _serve(app):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("example app did not start")
        time.sleep(0.01)
    return server, f"http://127.0.0.1:{port}", thread
