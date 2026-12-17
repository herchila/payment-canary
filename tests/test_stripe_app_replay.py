"""Real-app Stripe replay: wait for Stripe's delivery, post once, require applied == 1."""

import json

import httpx
import pytest
import respx

from payment_canary.catalog import RunCatalog
from payment_canary.checks.registry import build_checks
from payment_canary.checks.stripe_concurrent_replay import StripeConcurrentReplayCheck
from payment_canary.checks.stripe_replay import StripeAppReplayCheck, StripeReplayCheck
from payment_canary.config import Settings
from tests.stripe_fixtures import SK_TEST, event

WEBHOOK_URL = "https://webhook.test/stripe"
STATE_URL = "https://state.test/payments"
SECRET = "whsec_test_secret_value_123456"
TOKEN = "state-token-value-123456"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "WEBHOOK_URL": WEBHOOK_URL,
        "STRIPE_WEBHOOK_SECRET": SECRET,
        "STATE_URL": STATE_URL,
        "STATE_TOKEN": TOKEN,
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "5",
        "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "1",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def _catalog() -> RunCatalog:
    payload = json.dumps(event(event_id="evt_app", payment_id="pi_app"))
    return RunCatalog(event_payload=payload, payment_intent_id="pi_app")


def _state(*, deliveries: int, applied: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "status": "succeeded",
            "deliveries": deliveries,
            "applied": applied,
            "updated_at": "2026-12-15T12:00:00Z",
        },
    )


def test_app_replay_waits_for_stripes_delivery_then_requires_applied_one() -> None:
    queued = [
        httpx.Response(404),
        _state(deliveries=0, applied=0),
        _state(deliveries=1, applied=1),
        _state(deliveries=2, applied=1),
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.url.params["provider"] == "stripe"
        assert request.url.params["ref"] == "pi_app"
        return queued.pop(0)

    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        respx.get(STATE_URL).mock(side_effect=respond)
        result = StripeAppReplayCheck(
            _settings(),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
        methods = [call.request.method for call in respx.calls]

    assert result.ok is True
    assert result.detail == (
        "Stripe delivered the event for pi_app. Replayed it once. STATE_URL applied is 1."
    )
    assert methods == ["GET", "GET", "GET", "POST", "GET"]
    assert SECRET not in result.detail
    assert TOKEN not in result.detail
    assert "v1=" not in result.detail


def test_app_replay_reports_applied_two_as_failure() -> None:
    queued = [
        _state(deliveries=1, applied=1),
        _state(deliveries=2, applied=2),
    ]
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        respx.get(STATE_URL).mock(side_effect=lambda _request: queued.pop(0))
        result = StripeAppReplayCheck(
            _settings(),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
        posts = [call for call in respx.calls if call.request.method == "POST"]

    assert result.ok is False
    assert result.unverified is False
    assert result.status == "fail"
    assert "STATE_URL applied is 2; expected 1." in result.detail
    assert len(posts) == 1
    assert SECRET not in result.detail
    assert TOKEN not in result.detail


@pytest.mark.parametrize("applied", [0, 3])
def test_app_replay_rejects_any_applied_other_than_one(applied: int) -> None:
    queued = [
        _state(deliveries=1, applied=1),
        _state(deliveries=2, applied=applied),
    ]
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        respx.get(STATE_URL).mock(side_effect=lambda _request: queued.pop(0))
        result = StripeAppReplayCheck(
            _settings(),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
    assert result.ok is False
    assert f"STATE_URL applied is {applied}; expected 1." in result.detail


def test_app_replay_does_not_post_when_stripe_never_delivers() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        respx.get(STATE_URL).mock(return_value=httpx.Response(404))
        result = StripeAppReplayCheck(
            _settings(),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
        posts = [call for call in respx.calls if call.request.method == "POST"]
    assert result.ok is False
    assert "did not show Stripe's delivery" in result.detail
    assert posts == []
    assert SECRET not in result.detail


def test_run_selects_app_replay_only_when_the_webhook_is_the_replay_target() -> None:
    app_checks = build_checks(_settings())
    lab_checks = build_checks(_settings(REPLAY_WEBHOOK_URL="http://127.0.0.1:8765/stripe/webhook"))
    missing_state = build_checks(_settings(STATE_URL=""))
    assert isinstance(app_checks[1], StripeConcurrentReplayCheck)
    assert isinstance(app_checks[2], StripeAppReplayCheck)
    assert isinstance(lab_checks[1], StripeConcurrentReplayCheck)
    assert isinstance(lab_checks[2], StripeReplayCheck)
    assert isinstance(missing_state[1], StripeConcurrentReplayCheck)
    assert isinstance(missing_state[2], StripeReplayCheck)
