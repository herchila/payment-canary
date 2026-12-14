import json

import httpx
import pytest
import respx
import stripe

from payment_canary.checks.stripe_out_of_order import StripeOutOfOrderCheck
from payment_canary.config import Settings
from tests.stripe_fixtures import SK_TEST

WEBHOOK_URL = "https://webhook.test/stripe"
STATE_URL = "https://state.test/payments"
SECRET = "whsec_test_secret_value_123456"
PAYMENT_ID = "pi_test_123"


class FakeClock:
    def monotonic(self) -> float:
        return 0.0

    def sleep(self, seconds: float) -> None:
        return None


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "WEBHOOK_URL": WEBHOOK_URL,
        "STRIPE_WEBHOOK_SECRET": SECRET,
        "STATE_URL": STATE_URL,
        "PAYMENT_CANARY_PAYMENT_INTENT_ID": PAYMENT_ID,
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def test_out_of_order_sends_succeeded_before_created_and_accepts_final_status() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        respx.get(STATE_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "status": "succeeded",
                    "deliveries": 2,
                    "applied": 1,
                    "updated_at": "2026-12-03T18:00:00Z",
                },
            )
        )
        result = StripeOutOfOrderCheck(_settings(), clock=FakeClock(), now=_now).run()
        posts = [call for call in respx.calls if call.request.method == "POST"]
        state = [call for call in respx.calls if call.request.method == "GET"]

    assert result.ok is True
    assert result.skipped is False
    assert "payment_intent.succeeded then payment_intent.created" in result.detail
    types = [json.loads(call.request.content.decode())["type"] for call in posts]
    assert types == ["payment_intent.succeeded", "payment_intent.created"]
    assert state[0].request.url.params["provider"] == "stripe"
    assert state[0].request.url.params["ref"] == PAYMENT_ID
    for call in posts:
        body = call.request.content.decode()
        header = call.request.headers["Stripe-Signature"]
        assert stripe.WebhookSignature.verify_header(body, header, SECRET, tolerance=None)
        assert SECRET not in header
    assert SECRET not in result.detail
    assert "v1=" not in result.detail


def test_out_of_order_fails_when_final_status_does_not_match() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        respx.get(STATE_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "status": "requires_payment_method",
                    "deliveries": 2,
                    "applied": 1,
                    "updated_at": "2026-12-03T18:00:00Z",
                },
            )
        )
        result = StripeOutOfOrderCheck(_settings(), clock=FakeClock(), now=_now).run()
    assert result.ok is False
    assert "requires_payment_method" in result.detail
    assert "succeeded" in result.detail


def test_out_of_order_is_skipped_without_state_url_and_sends_nothing() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(500))
        result = StripeOutOfOrderCheck(
            _settings(STATE_URL=""),
            clock=FakeClock(),
            now=_now,
        ).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert result.skipped is True
    assert result.status == "skipped"
    assert "STATE_URL is not set" in result.detail


def test_out_of_order_fails_when_webhook_is_missing_but_state_is_set() -> None:
    with respx.mock:
        result = StripeOutOfOrderCheck(
            _settings(WEBHOOK_URL="", STRIPE_WEBHOOK_SECRET=""),
            clock=FakeClock(),
            now=_now,
        ).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert result.skipped is False
    assert "WEBHOOK_URL is empty" in result.detail


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({"STRIPE_WEBHOOK_SECRET": ""}, "STRIPE_WEBHOOK_SECRET is empty"),
        ({"WEBHOOK_URL": "file:///tmp/hook"}, "http or https"),
    ],
)
def test_out_of_order_rejects_bad_webhook_config(env: dict[str, str], match: str) -> None:
    with respx.mock:
        result = StripeOutOfOrderCheck(_settings(**env), clock=FakeClock(), now=_now).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert match in result.detail


def _now() -> float:
    return 1_700_000_000
