import httpx
import respx

from payment_canary.checks.stripe_drift import StripeDriftCheck
from payment_canary.config import Settings
from tests.stripe_fixtures import (
    RK_LIVE,
    SK_LIVE,
    SK_TEST,
    webhook_endpoint,
    webhook_endpoint_list,
)

API = "https://api.stripe.com"
PIN = "2026-11-18.endive"
WEBHOOK_URL = "https://webhook.test/stripe"


class FakeClock:
    def monotonic(self) -> float:
        return 0.0

    def sleep(self, seconds: float) -> None:
        return None


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "PAYMENT_CANARY_STRIPE_API_VERSION": PIN,
        "WEBHOOK_URL": WEBHOOK_URL,
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def _endpoints(*endpoints: dict) -> None:
    respx.get(url__regex=rf"{API}/v1/webhook_endpoints(\?|$)").mock(
        return_value=httpx.Response(200, json=webhook_endpoint_list(*endpoints))
    )


def test_matching_api_version_passes() -> None:
    with respx.mock:
        _endpoints(webhook_endpoint(api_version=PIN))
        result = StripeDriftCheck(_settings(), clock=FakeClock()).run()
    assert result.ok is True
    assert PIN in result.detail
    assert "we_test_123" in result.detail


def test_mismatch_fails() -> None:
    with respx.mock:
        _endpoints(webhook_endpoint(api_version="2020-08-27"))
        result = StripeDriftCheck(_settings(), clock=FakeClock()).run()
    assert result.ok is False
    assert "2020-08-27" in result.detail
    assert PIN in result.detail


def test_unset_endpoint_version_fails() -> None:
    with respx.mock:
        _endpoints(webhook_endpoint(api_version=None))
        result = StripeDriftCheck(_settings(), clock=FakeClock()).run()
    assert result.ok is False
    assert "unset" in result.detail


def test_missing_pin_fails_before_http() -> None:
    with respx.mock:
        _endpoints(webhook_endpoint())
        result = StripeDriftCheck(
            _settings(PAYMENT_CANARY_STRIPE_API_VERSION=""),
            clock=FakeClock(),
        ).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert "PAYMENT_CANARY_STRIPE_API_VERSION is empty" in result.detail


def test_multiple_endpoints_use_webhook_url() -> None:
    with respx.mock:
        _endpoints(
            webhook_endpoint("we_other", url="https://other.test/hook", api_version="2020-08-27"),
            webhook_endpoint("we_receiver", url=WEBHOOK_URL, api_version=PIN),
        )
        result = StripeDriftCheck(_settings(), clock=FakeClock()).run()
    assert result.ok is True
    assert "we_receiver" in result.detail


def test_multiple_endpoints_without_url_fail() -> None:
    with respx.mock:
        _endpoints(
            webhook_endpoint("we_a", url="https://a.test/hook"),
            webhook_endpoint("we_b", url="https://b.test/hook"),
        )
        result = StripeDriftCheck(_settings(WEBHOOK_URL=""), clock=FakeClock()).run()
    assert result.ok is False
    assert "Set WEBHOOK_URL" in result.detail


def test_drift_rejects_secret_live_key_without_http() -> None:
    with respx.mock:
        _endpoints(webhook_endpoint())
        result = StripeDriftCheck(_settings(STRIPE_API_KEY=SK_LIVE), clock=FakeClock()).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert "sk_live_" in result.detail
    assert SK_LIVE not in result.detail


def test_drift_allows_restricted_live_key() -> None:
    with respx.mock:
        _endpoints(webhook_endpoint(livemode=True))
        result = StripeDriftCheck(_settings(STRIPE_API_KEY=RK_LIVE), clock=FakeClock()).run()
    assert result.ok is True
