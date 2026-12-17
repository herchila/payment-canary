import json
from urllib.parse import parse_qs

import httpx
import pytest
import respx
import stripe

from payment_canary.catalog import RunCatalog
from payment_canary.checks.stripe_replay import StripeReplayCheck
from payment_canary.config import Settings
from payment_canary.runner import run_checks
from tests.stripe_fixtures import (
    RK_LIVE,
    SK_LIVE,
    SK_TEST,
    event,
    install,
    mock_webhook_signature_gate,
)

WEBHOOK_URL = "https://webhook.test/stripe"
STATE_URL = "https://state.test/payments"
SECRET = "whsec_test_secret_value_123456"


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
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "5",
        "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "1",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def test_replay_signs_the_roundtrip_event_and_accepts_count_one() -> None:
    reads = {"n": 0}

    def _state(request: httpx.Request) -> httpx.Response:
        assert request.url.params["provider"] == "stripe"
        assert request.url.params["ref"] == "pi_test_123"
        reads["n"] += 1
        if reads["n"] == 1:
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "deliveries": 2,
                "applied": 1,
                "updated_at": "2026-12-03T18:00:00Z",
            },
        )

    with respx.mock:
        install()
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        respx.get(STATE_URL).mock(side_effect=_state)
        result = StripeReplayCheck(
            _settings(STATE_URL=STATE_URL),
            clock=FakeClock(),
            now=_now,
        ).run()
        posts = _webhook_posts()
        creates = [call for call in respx.calls if call.request.url.path == "/v1/payment_intents"]

    assert result.ok is True
    assert "applied increased by 1" in result.detail
    assert SECRET not in result.detail
    assert "v1=" not in result.detail
    assert len(posts) == 2
    assert posts[0].request.content == posts[1].request.content
    first_signature = posts[0].request.headers["Stripe-Signature"]
    second_signature = posts[1].request.headers["Stripe-Signature"]
    assert first_signature == second_signature
    body = posts[0].request.content.decode()
    header = posts[0].request.headers["Stripe-Signature"]
    assert stripe.WebhookSignature.verify_header(body, header, SECRET, tolerance=None)
    payload = json.loads(body)
    assert payload["type"] == "payment_intent.succeeded"
    assert payload["data"]["object"]["id"] == "pi_test_123"
    assert len(creates) == 1
    created = parse_qs(creates[0].request.content.decode())
    assert created["automatic_payment_methods[enabled]"] == ["true"]
    assert created["automatic_payment_methods[allow_redirects]"] == ["never"]
    assert created["payment_method"] == ["pm_card_visa"]


def test_replay_without_state_url_does_not_check_idempotency() -> None:
    with respx.mock:
        install()
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        result = StripeReplayCheck(_settings(), clock=FakeClock(), now=_now).run()
        state_calls = [call for call in respx.calls if "state.test" in str(call.request.url)]
    assert result.ok is False
    assert result.unverified is True
    assert result.status == "unverified"
    assert "idempotency is unverified" in result.detail
    assert state_calls == []


@pytest.mark.parametrize("status_code", [500, 302])
def test_replay_fails_when_the_first_post_is_not_2xx(status_code: int) -> None:
    with respx.mock:
        catalog = RunCatalog(event_payload=_sample_payload())
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(status_code))
        result = StripeReplayCheck(
            _settings(),
            catalog=catalog,
            clock=FakeClock(),
            now=_now,
        ).run()
        assert len(_webhook_posts()) == 1
    assert result.ok is False
    assert "Webhook POST 1" in result.detail
    assert str(status_code) in result.detail
    assert SECRET not in result.detail
    assert "v1=" not in result.detail


def test_replay_fails_when_the_second_post_is_not_2xx() -> None:
    codes = [200, 503]

    def _post(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(codes.pop(0))

    with respx.mock:
        catalog = RunCatalog(event_payload=_sample_payload())
        respx.post(WEBHOOK_URL).mock(side_effect=_post)
        result = StripeReplayCheck(_settings(), catalog=catalog, clock=FakeClock(), now=_now).run()
    assert result.ok is False
    assert "Webhook POST 2" in result.detail
    assert "503" in result.detail


def test_replay_fails_when_the_payment_was_recorded_twice() -> None:
    with respx.mock:
        catalog = RunCatalog(event_payload=_sample_payload())
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        responses = [
            httpx.Response(404),
            httpx.Response(
                200,
                json={
                    "status": "succeeded",
                    "deliveries": 2,
                    "applied": 2,
                    "updated_at": "2026-12-03T18:00:00Z",
                },
            ),
        ]
        respx.get(STATE_URL).mock(side_effect=lambda _request: responses.pop(0))
        result = StripeReplayCheck(
            _settings(STATE_URL=STATE_URL),
            catalog=catalog,
            clock=FakeClock(),
            now=_now,
        ).run()
    assert result.ok is False
    assert "applied increased by 2" in result.detail


def test_replay_posts_to_replay_webhook_url_when_it_is_set() -> None:
    replay_url = "https://replay.test/stripe"
    with respx.mock:
        respx.post(replay_url).mock(return_value=httpx.Response(204))
        result = StripeReplayCheck(
            _settings(REPLAY_WEBHOOK_URL=replay_url),
            catalog=RunCatalog(event_payload=_sample_payload()),
            clock=FakeClock(),
            now=_now,
        ).run()
        hosts = {call.request.url.host for call in respx.calls}
        call_count = respx.calls.call_count
    assert result.unverified is True
    assert call_count == 2
    assert hosts == {"replay.test"}


def test_replay_rejects_a_live_key_before_creating_a_payment() -> None:
    with respx.mock:
        install()
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        result = StripeReplayCheck(
            _settings(STRIPE_API_KEY=SK_LIVE),
            clock=FakeClock(),
            now=_now,
        ).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert "sk_live_" in result.detail
    assert SK_LIVE not in result.detail


def test_replay_of_an_event_id_uses_live_read_and_allows_rk_live() -> None:
    with respx.mock:
        respx.get("https://api.stripe.com/v1/events/evt_test_123").mock(
            return_value=httpx.Response(200, json=event())
        )
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        result = StripeReplayCheck(
            _settings(
                STRIPE_API_KEY=RK_LIVE,
                PAYMENT_CANARY_EVENT_ID="evt_test_123",
            ),
            clock=FakeClock(),
            now=_now,
        ).run()
        posts = [call for call in respx.calls if call.request.method == "POST"]
    assert result.unverified is True
    assert result.status == "unverified"
    assert posts
    assert all(call.request.url.host == "webhook.test" for call in posts)


def test_replay_of_an_event_id_rejects_sk_live_without_http() -> None:
    with respx.mock:
        respx.get("https://api.stripe.com/v1/events/evt_test_123").mock(
            return_value=httpx.Response(200, json=event())
        )
        result = StripeReplayCheck(
            _settings(STRIPE_API_KEY=SK_LIVE, PAYMENT_CANARY_EVENT_ID="evt_test_123"),
            clock=FakeClock(),
            now=_now,
        ).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert "sk_live_" in result.detail


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({"WEBHOOK_URL": "", "STRIPE_WEBHOOK_SECRET": SECRET}, "WEBHOOK_URL is empty"),
        (
            {"WEBHOOK_URL": WEBHOOK_URL, "STRIPE_WEBHOOK_SECRET": ""},
            "STRIPE_WEBHOOK_SECRET is empty",
        ),
        (
            {"WEBHOOK_URL": "ftp://webhook.test/stripe", "STRIPE_WEBHOOK_SECRET": SECRET},
            "http or https",
        ),
        (
            {
                "WEBHOOK_URL": WEBHOOK_URL,
                "STRIPE_WEBHOOK_SECRET": "sk_test_512345678901234567890abc",
            },
            "whsec_",
        ),
    ],
)
def test_replay_rejects_missing_or_invalid_webhook_config(env: dict[str, str], match: str) -> None:
    with respx.mock:
        result = StripeReplayCheck(_settings(**env), clock=FakeClock(), now=_now).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert match in result.detail
    assert SECRET not in result.detail


def test_run_creates_one_payment_and_skips_out_of_order_without_state() -> None:
    output = _Buffer()
    with respx.mock:
        install()
        mock_webhook_signature_gate(WEBHOOK_URL, SECRET, ok_status=200)
        code = run_checks(
            _settings(PAYMENT_CANARY_STRIPE_API_VERSION="2026-11-18.endive"),
            clock=FakeClock(),
            env={},
            stdout=output,
        )
        creates = [
            call
            for call in respx.calls
            if call.request.method == "POST" and call.request.url.path == "/v1/payment_intents"
        ]
        webhooks = _webhook_posts()
    assert code == 0
    assert len(creates) == 1
    assert len(webhooks) == 8
    text = output.getvalue()
    assert "stripe.concurrent_replay: unverified —" in text
    assert "stripe.replay: unverified —" in text
    assert "stripe.signature_checks: ok —" in text
    assert "stripe.out_of_order: skipped —" in text
    assert "1 skipped" in text
    assert "2 unverified" in text


def _now() -> float:
    return 1_700_000_000


def _sample_payload() -> str:
    return json.dumps(event(), separators=(",", ":"))


def _webhook_posts():
    return [call for call in respx.calls if call.request.url.host == "webhook.test"]


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
