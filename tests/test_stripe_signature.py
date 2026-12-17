"""stripe.signature_checks against real handlers and mocked HTTP."""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import Response

from payment_canary.checks.stripe_signature import (
    STALE_SECONDS,
    StripeSignatureCheck,
    forge_webhook_secret,
)
from payment_canary.config import Settings
from payment_canary.webhooks import sign_webhook_payload
from receiver.app import create_app
from tests.stripe_fixtures import SK_TEST

SECRET = "whsec_test_secret_value_123456"
TOKEN = "state-token-value"
NOW = 1_800_000_000
WEBHOOK = "https://webhook.test/hook"
STATE = "https://state.test/payments"
LABELS = ("invalid signature", "missing signature", "old timestamp")


def _stripe_app():
    path = Path(__file__).resolve().parents[1] / "examples" / "stripe-app" / "app.py"
    spec = importlib.util.spec_from_file_location("stripe_example_app_sig", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_APP = _stripe_app()


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "WEBHOOK_URL": WEBHOOK,
        "STRIPE_WEBHOOK_SECRET": SECRET,
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def _buggy(*, status: int, apply: bool) -> FastAPI:
    box = {"n": 0}
    app = FastAPI()

    @app.post("/hook")
    async def hook() -> Response:
        box["n"] += int(apply)
        return Response(status_code=status)

    @app.get("/state")
    def state(provider: str, ref: str) -> dict[str, object]:
        count = box["n"]
        return {"status": "none", "deliveries": count, "applied": count, "updated_at": "t"}

    return app


def _run(app: FastAPI, **overrides: str):
    env = {"WEBHOOK_URL": "http://app.test/hook", "STATE_URL": "http://app.test/state"}
    env.update(overrides)
    with TestClient(app) as client:
        return StripeSignatureCheck(_settings(**env), client=client).run()


def _cases(detail: str, note: str) -> None:
    for label in LABELS:
        assert f"{label}: {note}" in detail
    assert SECRET not in detail and "v1=" not in detail


@pytest.mark.parametrize(
    ("status", "apply", "http_note", "state_note"),
    [
        (200, True, "fail HTTP 200", "changed from 0 to 3"),
        (400, True, "ok HTTP 400", "changed from 0 to 3"),
        (500, False, "fail HTTP 500", "stayed 0"),
    ],
)
def test_buggy_handlers_fail(status: int, apply: bool, http_note: str, state_note: str) -> None:
    result = _run(_buggy(status=status, apply=apply))
    assert result.ok is False and result.status == "fail"
    _cases(result.detail, http_note)
    assert state_note in result.detail


@pytest.mark.parametrize(
    ("path", "kind"),
    [("/webhooks/stripe", "app"), ("/stripe/webhook", "receiver")],
)
def test_hardened_handlers_pass(tmp_path: Path, path: str, kind: str) -> None:
    if kind == "app":
        db_path = str(tmp_path / "a.sqlite3")
        app = _APP.create_app(db_path=db_path, webhook_secret=SECRET, state_token=TOKEN)
    else:
        app = create_app(webhook_secret=SECRET, state_token=TOKEN)
    result = _run(app, WEBHOOK_URL=f"http://app.test{path}", STATE_TOKEN=TOKEN)
    assert result.ok is True, result.detail
    _cases(result.detail, "ok HTTP 400")
    assert "stayed 0" in result.detail and TOKEN not in result.detail


def test_three_probe_shapes() -> None:
    with respx.mock:
        respx.post(WEBHOOK).mock(return_value=httpx.Response(400))
        respx.get(STATE).mock(return_value=httpx.Response(404))
        result = StripeSignatureCheck(
            _settings(STATE_URL=STATE, STATE_TOKEN=TOKEN),
            now=lambda: float(NOW),
        ).run()
        posts = [call for call in respx.calls if call.request.method == "POST"]
    assert result.ok, result.detail
    payload = posts[0].request.content.decode()
    assert all(call.request.content.decode() == payload for call in posts)
    event = json.loads(payload)
    ref = event["data"]["object"]["id"]
    assert event["type"] == "payment_intent.succeeded" and event["livemode"] is False
    assert ref.startswith("pi_canary_sigcheck_")
    assert event["id"].startswith("evt_canary_sigcheck_")
    forged = forge_webhook_secret(SECRET)
    signed = posts[0].request.headers["Stripe-Signature"]
    assert signed == sign_webhook_payload(payload, forged, NOW) and forged != SECRET
    assert "Stripe-Signature" not in posts[1].request.headers
    stale = sign_webhook_payload(payload, SECRET, NOW - STALE_SECONDS)
    assert posts[2].request.headers["Stripe-Signature"] == stale
    assert SECRET not in result.detail and "v1=" not in result.detail


def test_missing_webhook_or_secret_is_skipped_and_sends_nothing() -> None:
    with respx.mock:
        no_url = StripeSignatureCheck(_settings(WEBHOOK_URL="")).run()
        no_secret = StripeSignatureCheck(_settings(STRIPE_WEBHOOK_SECRET="")).run()
        assert respx.calls.call_count == 0
    assert no_url.skipped and "WEBHOOK_URL is not set" in no_url.detail
    assert no_secret.skipped and "STRIPE_WEBHOOK_SECRET is not set" in no_secret.detail
