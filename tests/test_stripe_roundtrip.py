from urllib.parse import parse_qs

import httpx
import pytest
import respx

from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.config import Settings
from payment_canary.runner import run_checks
from tests.stripe_fixtures import (
    RK_LIVE,
    RK_TEST,
    SK_LIVE,
    SK_TEST,
    event,
    event_list,
    install,
    payment_intent,
)

API = "https://api.stripe.com"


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
        "PAYMENT_CANARY_AMOUNT": "80",
        "PAYMENT_CANARY_CURRENCY": "eur",
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "5",
        "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "1",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def test_roundtrip_succeeds_after_pending_webhooks_reach_zero() -> None:
    clock = FakeClock()
    with respx.mock:
        install()
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=clock,
            run_id="run-test-1",
            now=lambda: 1_700_000_100,
        ).run()
        create = _call("POST", "/v1/payment_intents")
        confirm = _call("POST", "/v1/payment_intents/pi_test_123/confirm")
        listed = _call("GET", "/v1/events")
        retrieved = _call("GET", "/v1/events/evt_test_123")

    assert result.ok is True
    assert "pi_test_123" in result.detail
    assert "evt_test_123" in result.detail
    assert "pending_webhooks=0" in result.detail
    assert "run_id=run-test-1" in result.detail
    assert clock.now == 0

    created = parse_qs(create.request.content.decode())
    assert created["amount"] == ["80"]
    assert created["currency"] == ["eur"]
    assert created["payment_method"] == ["pm_card_visa"]
    assert created["automatic_payment_methods[enabled]"] == ["true"]
    assert created["automatic_payment_methods[allow_redirects]"] == ["never"]
    assert "confirm" not in created
    assert created["metadata[payment_canary]"] == ["payment-canary"]
    assert created["metadata[check]"] == ["stripe.roundtrip"]
    assert created["metadata[run_id]"] == ["run-test-1"]
    assert create.request.headers["Idempotency-Key"] == "run-test-1:create"
    assert create.request.headers["Authorization"] == f"Bearer {SK_TEST}"

    confirmed = parse_qs(confirm.request.content.decode())
    assert confirmed["payment_method"] == ["pm_card_visa"]
    assert confirm.request.headers["Idempotency-Key"] == "run-test-1:confirm"
    assert "type=payment_intent.succeeded" in str(listed.request.url)
    assert "created[gte]=" in str(listed.request.url)
    assert retrieved.request.method == "GET"


def test_roundtrip_accepts_restricted_test_key() -> None:
    with respx.mock:
        install()
        result = StripeRoundtripCheck(
            _settings(STRIPE_API_KEY=RK_TEST).stripe,
            clock=FakeClock(),
            run_id="run-rk",
        ).run()
        create = _call("POST", "/v1/payment_intents")
    assert result.ok is True
    assert create.request.headers["Authorization"] == f"Bearer {RK_TEST}"


def test_timeout_reports_remaining_pending_webhooks() -> None:
    clock = FakeClock()

    def _retrieve(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=event(pending_webhooks=4))

    with respx.mock:
        install(retrieve_callback=_retrieve)
        result = StripeRoundtripCheck(
            _settings(
                PAYMENT_CANARY_TIMEOUT_SECONDS="3",
                PAYMENT_CANARY_POLL_INTERVAL_SECONDS="1",
            ).stripe,
            clock=clock,
            run_id="run-timeout",
        ).run()
        retrieves = [
            call
            for call in respx.calls
            if call.request.method == "GET" and "/v1/events/evt_" in str(call.request.url)
        ]

    assert result.ok is False
    assert "pending_webhooks=4" in result.detail
    assert "evt_test_123" in result.detail
    assert "pi_test_123" in result.detail
    assert "Timeout of 3s" in result.detail
    assert clock.now == 3
    assert len(retrieves) == 4


def test_event_not_found() -> None:
    clock = FakeClock()

    def _events(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=event_list(event(event_id="evt_other", payment_id="pi_other")),
        )

    with respx.mock:
        install(events_callback=_events)
        result = StripeRoundtripCheck(
            _settings(PAYMENT_CANARY_TIMEOUT_SECONDS="3").stripe,
            clock=clock,
            run_id="run-missing",
        ).run()
        retrieves = [
            call
            for call in respx.calls
            if call.request.method == "GET" and "/v1/events/evt_" in str(call.request.url)
        ]

    assert result.ok is False
    assert "Event payment_intent.succeeded for pi_test_123 did not appear" in result.detail
    assert "3s" in result.detail
    assert retrieves == []
    assert clock.now == 3


def test_payment_that_does_not_succeed() -> None:
    with respx.mock:
        install(confirmed_status="requires_payment_method")
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-failed",
        ).run()
        event_calls = [call for call in respx.calls if call.request.method == "GET"]

    assert result.ok is False
    assert "did not succeed" in result.detail
    assert "requires_payment_method" in result.detail
    assert event_calls == []


def test_confirm_card_error_fails_without_listing_events() -> None:
    with respx.mock:
        respx.post(f"{API}/v1/payment_intents").mock(
            return_value=httpx.Response(200, json=payment_intent())
        )
        respx.post(url__regex=r".*/confirm$").mock(
            return_value=httpx.Response(
                402,
                json={
                    "error": {
                        "type": "card_error",
                        "code": "card_declined",
                        "message": "Your card was declined.",
                    }
                },
            )
        )
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-declined",
        ).run()
        assert not any(call.request.method == "GET" for call in respx.calls)

    assert result.ok is False
    assert "confirming" in result.detail
    assert "declined" in result.detail
    assert SK_TEST not in result.detail


def test_paginates_until_the_matching_event() -> None:
    def _events(request: httpx.Request) -> httpx.Response:
        if "starting_after" in str(request.url):
            return httpx.Response(200, json=event_list(event(pending_webhooks=2)))
        return httpx.Response(
            200,
            json=event_list(
                event(event_id="evt_other", payment_id="pi_other"),
                has_more=True,
            ),
        )

    with respx.mock:
        install(events_callback=_events)
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-page",
        ).run()

    assert result.ok is True
    assert "pending_webhooks=0" in result.detail


def test_livemode_response_aborts_before_confirm() -> None:
    with respx.mock:
        install(livemode=True)
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-live-object",
        ).run()
        posts = [call for call in respx.calls if call.request.method == "POST"]

    assert result.ok is False
    assert "livemode" in result.detail
    assert len(posts) == 1


@pytest.mark.parametrize("api_key", [SK_LIVE, RK_LIVE])
def test_live_keys_fail_before_any_http_call(api_key: str) -> None:
    with respx.mock:
        install()
        result = StripeRoundtripCheck(
            _settings(STRIPE_API_KEY=api_key).stripe,
            clock=FakeClock(),
            run_id="run-live-key",
        ).run()
        assert respx.calls.call_count == 0

    assert result.ok is False
    assert "rejected" in result.detail
    assert api_key not in result.detail
    prefix = "sk_live_" if api_key.startswith("sk_live_") else "rk_live_"
    assert prefix in result.detail


def test_runner_exit_code_follows_the_roundtrip(tmp_path) -> None:
    summary = tmp_path / "summary.md"
    output = _Buffer()
    with respx.mock:
        install(confirmed_status="requires_payment_method")
        code = run_checks(
            _settings(),
            env={"GITHUB_STEP_SUMMARY": str(summary)},
            stdout=output,
            clock=FakeClock(),
        )
    assert code == 1
    assert "stripe.roundtrip: fail —" in output.getvalue()
    report = summary.read_text(encoding="utf-8")
    assert "| stripe.roundtrip | fail |" in report
    assert "requires_payment_method" in report


def _call(method: str, path: str):
    matches = [
        call
        for call in respx.calls
        if call.request.method == method and call.request.url.path == path
    ]
    assert matches, f"no hubo {method} {path}"
    return matches[0]


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
