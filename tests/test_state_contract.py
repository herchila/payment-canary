"""STATE_URL contract: idempotency, final status, auth, and bad responses."""

import json

import httpx
import pytest
import respx

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure
from payment_canary.checks.mp_replay import MercadoPagoReplayCheck
from payment_canary.checks.stripe_out_of_order import StripeOutOfOrderCheck
from payment_canary.checks.stripe_replay import StripeReplayCheck
from payment_canary.config import ConfigError, Settings
from payment_canary.state import fetch_payment_state
from tests.stripe_fixtures import SK_TEST, event

WEBHOOK_URL = "https://webhook.test/stripe"
STATE_URL = "https://state.test/payments"
SECRET = "whsec_test_secret_value_123456"
TOKEN = "state-token-value-123456"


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
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
        "PAYMENT_CANARY_PAYMENT_INTENT_ID": "pi_test_123",
    }
    env.update(overrides)
    return Settings.from_env(env)


def _catalog() -> RunCatalog:
    payload = json.dumps(event(event_id="evt_state", payment_id="pi_test_123"))
    return RunCatalog(event_payload=payload, payment_intent_id="pi_test_123")


def test_replay_passes_when_a_duplicate_delivery_keeps_count_at_one() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        state = _replay_states(_body())
        result = StripeReplayCheck(
            _settings(STATE_TOKEN=TOKEN),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()

    assert result.ok is True
    assert "applied increased by 1" in result.detail
    assert state.call_count == 2
    assert state.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert state.calls[1].request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in result.detail


def test_replay_fails_when_count_is_two() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        _replay_states(_body(applied=2))
        result = StripeReplayCheck(
            _settings(),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
        state_calls = [call for call in respx.calls if call.request.url.host == "state.test"]

    assert result.ok is False
    assert "applied increased by 2" in result.detail
    assert "Authorization" not in state_calls[0].request.headers


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
def test_replay_of_an_already_applied_event_is_ok(provider: str) -> None:
    """The event was already applied. Two more deliveries and no new apply is ok."""
    before = _body(deliveries=1, applied=1)
    after = _body(deliveries=3, applied=1)
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        _replay_states(after, before=before)
        result = _run_replay(provider)
        methods = [call.request.method for call in respx.calls]

    assert methods == ["GET", "POST", "POST", "GET"]
    assert result.ok is True
    assert result.unverified is False
    assert "applied increased by 0" in result.detail


def test_out_of_order_accepts_the_expected_final_status() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        state = respx.get(STATE_URL).mock(return_value=httpx.Response(200, json=_body()))
        result = StripeOutOfOrderCheck(
            _settings(STATE_TOKEN=TOKEN),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()

    assert result.ok is True
    assert result.skipped is False
    assert "STATE_URL status is succeeded" in result.detail
    assert state.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in result.detail


def test_out_of_order_fails_when_the_final_status_is_wrong() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        respx.get(STATE_URL).mock(
            return_value=httpx.Response(
                200,
                json=_body("requires_payment_method"),
            )
        )
        result = StripeOutOfOrderCheck(
            _settings(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()

    assert result.ok is False
    assert "requires_payment_method" in result.detail
    assert "succeeded" in result.detail


def test_state_url_non_2xx_and_bad_json_fail_clearly() -> None:
    with respx.mock:
        route = respx.get(STATE_URL).mock(return_value=httpx.Response(503, text="upstream"))
        with httpx.Client(timeout=5.0) as client:
            with pytest.raises(CheckFailure, match="STATE_URL returned HTTP 503"):
                fetch_payment_state(
                    client,
                    STATE_URL,
                    provider="stripe",
                    ref="pi_test_123",
                    token=TOKEN,
                )
        route.mock(return_value=httpx.Response(200, text="not-json"))
        with httpx.Client(timeout=5.0) as client:
            with pytest.raises(CheckFailure, match="STATE_URL did not return JSON"):
                fetch_payment_state(
                    client,
                    STATE_URL,
                    provider="stripe",
                    ref="pi_test_123",
                    token=TOKEN,
                )
    assert TOKEN not in "STATE_URL returned HTTP 503."


def _body(status: str = "succeeded", *, deliveries: int = 2, applied: int = 1) -> dict[str, object]:
    return {
        "status": status,
        "deliveries": deliveries,
        "applied": applied,
        "updated_at": "2026-12-03T18:00:00Z",
    }


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
@pytest.mark.parametrize(
    ("payload", "expect", "snippet"),
    [
        (_body(), "ok", "applied increased by 1"),
        (_body(applied=2), "fail", "Duplicate processing"),
        (_body(deliveries=2, applied=0), "fail", "Lost event"),
        (_body(deliveries=1, applied=2), "fail", "Duplicate processing"),
        (_body(deliveries=1), "unverified", "never reached"),
        ({"status": "succeeded", "applied": 1, "updated_at": "t"}, "unverified", "deliveries"),
        (
            {"status": "succeeded", "deliveries": 2, "applied": 1},
            "unverified",
            "updated_at",
        ),
        (
            {"status": "succeeded", "deliveries": "2", "applied": 1, "updated_at": "t"},
            "unverified",
            "non-integer",
        ),
        (
            {"status": "succeeded", "deliveries": True, "applied": 1, "updated_at": "t"},
            "unverified",
            "non-integer",
        ),
        ({"count": 1, "event_ids": ["evt_1"]}, "unverified", "missing or non-integer"),
    ],
)
def test_replay_verdict_for_each_provider(
    provider: str, payload: dict, expect: str, snippet: str
) -> None:
    """Mercado Pago rows are unit-tested with mocks.

    A local Mercado Pago sandbox run on 2026-12-14 had mp roundtrip, mp replay,
    and mp reconcile ok, and replay failed when the app applied the payment twice.
    The webhook was the canary's signed POST. Applied was counted in the app's
    canary recorder, not fulfillment.
    """
    env = {
        "MP_ACCESS_TOKEN": "TEST-1234567890abcdef",
        "MP_WEBHOOK_URL": WEBHOOK_URL,
        "MP_WEBHOOK_SECRET": "mp-webhook-secret-value",
        "MP_PAYMENT_ID": "4242",
        "MP_EXTERNAL_REFERENCE": "payment-canary-verdict",
    }
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        _replay_states(payload)
        if provider == "stripe":
            result = StripeReplayCheck(
                _settings(),
                catalog=_catalog(),
                clock=FakeClock(),
                now=lambda: 1_700_000_000,
            ).run()
        else:
            result = MercadoPagoReplayCheck(
                _settings(**env),
                clock=FakeClock(),
                now=lambda: 1_700_000_000,
            ).run()
    assert result.status == expect
    assert snippet in result.detail
    if snippet == "Lost event":
        assert "applied=0" in result.detail
        assert "Duplicate processing" not in result.detail
    if snippet == "Duplicate processing":
        assert "Lost event" not in result.detail


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
@pytest.mark.parametrize(
    ("problem", "snippet"),
    [("http", "HTTP 500"), ("timeout", "ConnectTimeout")],
)
def test_baseline_read_error_fails_and_does_not_post(
    provider: str, problem: str, snippet: str
) -> None:
    """A baseline that is not a 404 and not a body fails before any webhook POST."""
    with respx.mock:
        if problem == "http":
            respx.get(STATE_URL).mock(return_value=httpx.Response(500, text="upstream"))
        else:
            respx.get(STATE_URL).mock(side_effect=httpx.ConnectTimeout("deadline"))
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        result = _run_replay(provider)
        posts = [call for call in respx.calls if call.request.method == "POST"]

    assert result.status == "fail"
    assert result.unverified is False
    assert snippet in result.detail
    assert posts == []


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
def test_decreasing_counters_fail(provider: str) -> None:
    before = _body(deliveries=4, applied=2)
    after = _body(deliveries=3, applied=1)
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        _replay_states(after, before=before)
        result = _run_replay(provider)

    assert result.status == "fail"
    assert "decreased" in result.detail
    assert "deliveries -1" in result.detail
    assert "applied -1" in result.detail


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
def test_v1_baseline_is_unverified_and_does_not_post(provider: str) -> None:
    with respx.mock:
        respx.get(STATE_URL).mock(
            return_value=httpx.Response(200, json={"count": 1, "event_ids": ["evt_1"]})
        )
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(204))
        result = _run_replay(provider)
        posts = [call for call in respx.calls if call.request.method == "POST"]

    assert result.status == "unverified"
    assert "missing or non-integer" in result.detail
    assert posts == []


def test_out_of_order_unreadable_v2_body_is_unverified() -> None:
    with respx.mock:
        respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))
        respx.get(STATE_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "status": "succeeded",
                    "deliveries": "2",
                    "applied": 1,
                    "updated_at": "t",
                },
            )
        )
        result = StripeOutOfOrderCheck(
            _settings(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
    assert result.status == "unverified"
    assert result.unverified is True
    assert "non-integer" in result.detail


def _mp_env() -> dict[str, str]:
    return {
        "MP_ACCESS_TOKEN": "TEST-1234567890abcdef",
        "MP_WEBHOOK_URL": WEBHOOK_URL,
        "MP_WEBHOOK_SECRET": "mp-webhook-secret-value",
        "MP_PAYMENT_ID": "4242",
        "MP_EXTERNAL_REFERENCE": "payment-canary-verdict",
    }


def _run_replay(provider: str):
    if provider == "stripe":
        return StripeReplayCheck(
            _settings(),
            catalog=_catalog(),
            clock=FakeClock(),
            now=lambda: 1_700_000_000,
        ).run()
    return MercadoPagoReplayCheck(
        _settings(**_mp_env()),
        clock=FakeClock(),
        now=lambda: 1_700_000_000,
    ).run()


def _replay_states(after: dict, *, before: dict | None = None):
    queued = [
        httpx.Response(404) if before is None else httpx.Response(200, json=before),
        httpx.Response(200, json=after),
    ]

    def respond(_request: httpx.Request) -> httpx.Response:
        if not queued:
            raise AssertionError("STATE_URL was read more than twice")
        return queued.pop(0)

    return respx.get(STATE_URL).mock(side_effect=respond)


def test_state_token_with_spaces_is_rejected_before_http() -> None:
    with pytest.raises(ConfigError, match="STATE_TOKEN"):
        _settings(STATE_TOKEN="not a token")
