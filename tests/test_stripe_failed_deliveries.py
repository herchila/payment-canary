import httpx
import pytest
import respx

from payment_canary.checks.stripe_failed_deliveries import StripeFailedDeliveriesCheck
from payment_canary.config import Settings
from tests.stripe_fixtures import RK_LIVE, SK_LIVE, SK_TEST, event, event_list

API = "https://api.stripe.com"
NOW = 1_700_000_000


class FakeClock:
    def monotonic(self) -> float:
        return 0.0

    def sleep(self, seconds: float) -> None:
        return None


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "60",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
    }
    env.update(overrides)
    return Settings.from_env(env)


def _listed(*events: dict) -> None:
    respx.get(url__regex=r"https://api\.stripe\.com/v1/events(\?|$)").mock(
        return_value=httpx.Response(200, json=event_list(*events))
    )


def test_no_failed_deliveries_passes() -> None:
    with respx.mock:
        _listed()
        result = StripeFailedDeliveriesCheck(_settings(), clock=FakeClock(), now=_now).run()
        request = respx.calls[0].request
    assert result.ok is True
    assert "last 24h" in result.detail
    assert request.url.params["delivery_success"] == "false"


def test_overdue_pending_delivery_fails() -> None:
    overdue = event("evt_old", pending_webhooks=2)
    overdue["created"] = NOW - 3600
    with respx.mock:
        _listed(overdue)
        result = StripeFailedDeliveriesCheck(_settings(), clock=FakeClock(), now=_now).run()
    assert result.ok is False
    assert "evt_old" in result.detail
    assert "pending_webhooks=2" in result.detail


def test_recent_pending_delivery_does_not_fail() -> None:
    recent = event("evt_new", pending_webhooks=4)
    recent["created"] = NOW - 5
    with respx.mock:
        _listed(recent)
        result = StripeFailedDeliveriesCheck(_settings(), clock=FakeClock(), now=_now).run()
    assert result.ok is True


def test_failed_delivery_with_no_pending_webhooks_fails() -> None:
    failed = event("evt_failed", pending_webhooks=0)
    failed["created"] = NOW - 5
    with respx.mock:
        _listed(failed)
        result = StripeFailedDeliveriesCheck(_settings(), clock=FakeClock(), now=_now).run()
    assert result.ok is False
    assert "evt_failed (delivery failed)" in result.detail


def test_failed_deliveries_rejects_secret_live_key_without_http() -> None:
    with respx.mock:
        _listed()
        result = StripeFailedDeliveriesCheck(
            _settings(STRIPE_API_KEY=SK_LIVE),
            clock=FakeClock(),
            now=_now,
        ).run()
        assert respx.calls.call_count == 0
    assert result.ok is False
    assert "sk_live_" in result.detail
    assert SK_LIVE not in result.detail


def test_failed_deliveries_allows_restricted_live_key() -> None:
    with respx.mock:
        _listed()
        result = StripeFailedDeliveriesCheck(
            _settings(STRIPE_API_KEY=RK_LIVE),
            clock=FakeClock(),
            now=_now,
        ).run()
    assert result.ok is True


@pytest.mark.parametrize("api_key", [SK_LIVE])
def test_secret_live_key_is_not_in_the_detail(api_key: str) -> None:
    with respx.mock:
        result = StripeFailedDeliveriesCheck(
            _settings(STRIPE_API_KEY=api_key),
            clock=FakeClock(),
            now=_now,
        ).run()
    assert api_key not in result.detail


def _now() -> float:
    return float(NOW)
