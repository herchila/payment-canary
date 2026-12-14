import hashlib
import hmac
import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from payment_canary.cli import app
from payment_canary.mp_signature import manifest
from tests.stripe_fixtures import SK_TEST, install

API = "https://api.mercadopago.com"
WEBHOOK = "https://webhook.test/mercadopago"
STATE = "https://state.test/payments"
SECRET = "mp-webhook-secret-value"
TEST_TOKEN = "TEST-1234567890abcdef"
APP_TOKEN = "APP_USR-1234567890abcdef"

runner = CliRunner()


def test_roundtrip_creates_a_processed_order() -> None:
    with respx.mock:
        _install_roundtrip()
        result = runner.invoke(app, ["mp", "roundtrip"], env=_env())
        order_calls = [call for call in respx.calls if call.request.url.path == "/v1/orders"]
        card_calls = [call for call in respx.calls if call.request.url.path == "/v1/card_tokens"]

    assert result.exit_code == 0, result.output
    assert "mp.roundtrip: ok —" in result.stdout
    assert "status processed" in result.stdout
    assert "Created payment 77 " in result.stdout
    assert TEST_TOKEN not in result.output
    assert not any(call.request.url.path == "/v1/payments" for call in respx.calls)
    assert not any(call.request.url.path == "/users/me" for call in respx.calls)
    assert len(order_calls) == 1
    body = json.loads(order_calls[0].request.content)
    payment = body["transactions"]["payments"][0]
    assert body["total_amount"] == "50.00" == payment["amount"]
    assert payment["payment_method"]["id"] == "visa"
    assert payment["payment_method"]["token"] == "card-token"
    assert body["external_reference"].startswith("payment-canary-")
    assert body["payer"]["email"] == "test_user_canary@testuser.com"
    assert order_calls[0].request.headers["Authorization"] == f"Bearer {TEST_TOKEN}"
    assert order_calls[0].request.headers["X-Idempotency-Key"]
    assert card_calls[0].request.headers["X-Idempotency-Key"]
    assert (
        order_calls[0].request.headers["X-Idempotency-Key"]
        != card_calls[0].request.headers["X-Idempotency-Key"]
    )


@pytest.mark.parametrize("token", ["sk_test_512345678901234567890abc", ""])
def test_roundtrip_rejects_non_test_tokens_before_http(token: str) -> None:
    with respx.mock:
        _install_roundtrip()
        result = runner.invoke(app, ["mp", "roundtrip"], env=_env(MP_ACCESS_TOKEN=token))

    assert result.exit_code == 1
    assert respx.calls.call_count == 0
    if token:
        assert token not in result.stdout
        assert "rejected" in result.stdout
    else:
        assert "empty" in result.stdout


def test_roundtrip_refuses_app_usr_when_account_is_not_test_user() -> None:
    with respx.mock:
        respx.get(f"{API}/users/me").mock(
            return_value=httpx.Response(200, json={"id": 1, "tags": ["normal"]})
        )
        _install_roundtrip()
        result = runner.invoke(app, ["mp", "roundtrip"], env=_env(MP_ACCESS_TOKEN=APP_TOKEN))
        paths = [call.request.url.path for call in respx.calls]

    assert result.exit_code == 1
    assert paths == ["/users/me"]
    assert "rejected" in result.stdout
    assert "test_user" in result.stdout
    assert APP_TOKEN not in result.output


def test_roundtrip_fails_when_live_mode_is_true_for_an_unconfirmed_account() -> None:
    with respx.mock:
        _install_roundtrip(live_mode=True)
        result = runner.invoke(app, ["mp", "roundtrip"], env=_env())

    assert result.exit_code == 1
    assert "live_mode true" in result.stdout
    assert "not confirmed as test_user" in result.stdout
    assert TEST_TOKEN not in result.output


def test_roundtrip_accepts_live_mode_true_for_a_confirmed_test_user() -> None:
    with respx.mock:
        _install_test_user()
        _install_roundtrip(live_mode=True)
        result = runner.invoke(app, ["mp", "roundtrip"], env=_env(MP_ACCESS_TOKEN=APP_TOKEN))
        paths = [call.request.url.path for call in respx.calls]

    assert result.exit_code == 0, result.output
    assert "status processed" in result.stdout
    assert paths == ["/users/me", "/v1/card_tokens", "/v1/orders"]
    assert APP_TOKEN not in result.output


def test_replay_posts_the_signed_notification_twice_and_requires_count_one() -> None:
    with respx.mock:
        _install_roundtrip(payment_id=4242)
        webhook = respx.post(WEBHOOK).mock(return_value=httpx.Response(204))
        state = respx.get(STATE).mock(side_effect=_baseline_then(_state("approved")))
        result = runner.invoke(app, ["mp", "replay"], env=_env(STATE_URL=STATE))

    assert result.exit_code == 0, result.output
    assert "mp.replay: ok —" in result.stdout
    assert webhook.call_count == 2
    assert state.call_count == 2
    first, second = webhook.calls
    assert first.request.content == second.request.content
    assert first.request.headers["x-signature"] == second.request.headers["x-signature"]
    assert first.request.headers["x-request-id"] == second.request.headers["x-request-id"]
    data_id = first.request.url.params["data.id"]
    request_id = first.request.headers["x-request-id"]
    timestamp = int(first.request.headers["x-signature"].split(",", 1)[0].removeprefix("ts="))
    body = manifest(data_id, request_id, timestamp)
    digest = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
    assert first.request.headers["x-signature"] == f"ts={timestamp},v1={digest}"
    assert SECRET not in result.stdout
    assert state.calls[0].request.url.params["provider"] == "mercadopago"
    assert state.calls[0].request.url.params["ref"].startswith("payment-canary-")
    notification = json.loads(first.request.content)
    assert notification["data"]["id"] == data_id
    assert notification["live_mode"] is False


def test_replay_without_state_is_unverified() -> None:
    with respx.mock:
        _install_roundtrip()
        respx.post(WEBHOOK).mock(return_value=httpx.Response(200))
        result = runner.invoke(app, ["mp", "replay"], env=_env())

    assert result.exit_code == 0, result.output
    assert "mp.replay: unverified —" in result.stdout
    assert "unverified" in result.stdout


def test_replay_fails_when_the_second_post_is_not_2xx() -> None:
    with respx.mock:
        _install_roundtrip()
        respx.get(STATE).mock(return_value=httpx.Response(404))
        route = respx.post(WEBHOOK).mock(side_effect=[httpx.Response(204), httpx.Response(500)])
        result = runner.invoke(app, ["mp", "replay"], env=_env(STATE_URL=STATE))

    assert result.exit_code == 1
    assert route.call_count == 2
    assert "POST 2 returned HTTP 500" in result.stdout
    assert SECRET not in result.stdout


def test_replay_fails_when_count_is_not_one() -> None:
    with respx.mock:
        _install_roundtrip()
        respx.post(WEBHOOK).mock(return_value=httpx.Response(204))
        respx.get(STATE).mock(side_effect=_baseline_then(_state("approved", applied=2)))
        result = runner.invoke(app, ["mp", "replay"], env=_env(STATE_URL=STATE))

    assert result.exit_code == 1
    assert "applied increased by 2" in result.stdout


def test_replay_of_a_known_payment_does_not_create_one() -> None:
    with respx.mock:
        _install_roundtrip()
        respx.post(WEBHOOK).mock(return_value=httpx.Response(204))
        result = runner.invoke(
            app,
            ["mp", "replay"],
            env=_env(
                MP_ACCESS_TOKEN=APP_TOKEN,
                MP_PAYMENT_ID="pay-1",
                MP_EXTERNAL_REFERENCE="payment-canary-known",
            ),
        )
        creates = [call for call in respx.calls if "api.mercadopago.com" in str(call.request.url)]

    assert result.exit_code == 0, result.output
    assert creates == []
    assert "mp.replay: unverified —" in result.stdout
    assert APP_TOKEN not in result.stdout


def test_reconcile_skips_without_state_and_does_not_call_mercadopago() -> None:
    with respx.mock:
        result = runner.invoke(app, ["mp", "reconcile"], env=_env())

    assert result.exit_code == 0, result.output
    assert "mp.reconcile: skipped —" in result.stdout
    assert respx.calls.call_count == 0


def test_reconcile_fails_on_a_status_mismatch_and_a_missing_reference() -> None:
    with respx.mock:
        respx.get(f"{API}/v1/payments/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "paging": {"total": 2, "limit": 50, "offset": 0},
                    "results": [
                        _payment("ref-ok", status="approved"),
                        _payment("ref-bad", status="approved"),
                        _payment("", status="approved", payment_id=9),
                    ],
                },
            )
        )

        def state(request: httpx.Request) -> httpx.Response:
            ref = request.url.params["ref"]
            status = "approved" if ref == "ref-ok" else "rejected"
            return httpx.Response(200, json=_state(status, deliveries=1))

        respx.get(STATE).mock(side_effect=state)
        result = runner.invoke(app, ["mp", "reconcile"], env=_env(STATE_URL=STATE))
        search = respx.calls[0].request.url.params

    assert result.exit_code == 1
    assert "ref-bad" in result.stdout
    assert "no external_reference" in result.stdout
    assert search["range"] == "date_created"
    assert search["begin_date"]
    assert search["end_date"]
    assert TEST_TOKEN not in result.stdout


def test_reconcile_live_mode_true_requires_a_confirmed_test_user() -> None:
    payment = {**_payment("ref-ok"), "live_mode": True}
    found = {"paging": {"total": 1}, "results": [payment]}

    def run(tags: list[str]):
        with respx.mock:
            respx.get(f"{API}/users/me").mock(return_value=httpx.Response(200, json={"tags": tags}))
            respx.get(f"{API}/v1/payments/search").mock(
                return_value=httpx.Response(200, json=found)
            )
            if "test_user" in tags:
                respx.get(STATE).mock(return_value=httpx.Response(200, json=_state("approved")))
            result = runner.invoke(
                app, ["mp", "reconcile"], env=_env(MP_ACCESS_TOKEN=APP_TOKEN, STATE_URL=STATE)
            )
            assert not any(call.request.method == "POST" for call in respx.calls)
        assert APP_TOKEN not in result.output
        return result

    denied = run(["normal"])
    assert denied.exit_code == 1
    assert "live_mode true" in denied.stdout
    allowed = run(["normal", "test_user"])
    assert allowed.exit_code == 0, allowed.output


def test_reconcile_fails_when_count_is_zero() -> None:
    with respx.mock:
        respx.get(f"{API}/v1/payments/search").mock(
            return_value=httpx.Response(
                200,
                json={"paging": {"total": 1}, "results": [_payment("ref-missing")]},
            )
        )
        respx.get(STATE).mock(
            return_value=httpx.Response(200, json=_state("approved", deliveries=0, applied=0))
        )
        result = runner.invoke(app, ["mp", "reconcile"], env=_env(STATE_URL=STATE))

    assert result.exit_code == 1
    assert "applied 0" in result.stdout


def test_reconcile_passes_when_every_reference_matches() -> None:
    with respx.mock:
        respx.get(f"{API}/v1/payments/search").mock(
            return_value=httpx.Response(
                200,
                json={"paging": {"total": 1}, "results": [_payment("ref-ok", status="approved")]},
            )
        )
        respx.get(STATE).mock(return_value=httpx.Response(200, json=_state("approved")))
        result = runner.invoke(app, ["mp", "reconcile"], env=_env(STATE_URL=STATE))

    assert result.exit_code == 0, result.output
    assert "mp.reconcile: ok —" in result.stdout
    assert "Checked 1 payments" in result.stdout


def test_run_omits_mercadopago_until_the_token_is_set() -> None:
    with respx.mock:
        install()
        result = runner.invoke(app, ["run"], env=_stripe_run_env())

    assert result.exit_code == 0, result.output
    assert "mp.roundtrip" not in result.stdout
    assert not any("api.mercadopago.com" in str(call.request.url) for call in respx.calls)


def test_run_includes_mercadopago_when_the_token_is_set() -> None:
    with respx.mock:
        install()
        _install_roundtrip()
        respx.post(WEBHOOK).mock(return_value=httpx.Response(204))
        result = runner.invoke(
            app,
            ["run"],
            env=_stripe_run_env(
                MP_ACCESS_TOKEN=TEST_TOKEN,
                MP_WEBHOOK_URL=WEBHOOK,
                MP_WEBHOOK_SECRET=SECRET,
            ),
        )

    assert result.exit_code == 0, result.output
    assert "mp.roundtrip: ok —" in result.stdout
    assert "mp.replay: unverified —" in result.stdout
    assert "mp.reconcile: skipped —" in result.stdout


def _install_test_user() -> None:
    respx.get(f"{API}/users/me").mock(
        return_value=httpx.Response(200, json={"id": 1, "tags": ["normal", "test_user"]})
    )


def _install_roundtrip(*, payment_id: int = 77, live_mode: bool = False) -> None:
    respx.post(f"{API}/v1/card_tokens").mock(
        return_value=httpx.Response(201, json={"id": "card-token"})
    )

    def order(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            201,
            json={
                "id": "ORD-test",
                "status": "processed",
                "status_detail": "accredited",
                "live_mode": live_mode,
                "external_reference": body["external_reference"],
                "transactions": {
                    "payments": [
                        {
                            "id": payment_id,
                            "status": "processed",
                            "status_detail": "accredited",
                            "live_mode": live_mode,
                        }
                    ]
                },
            },
        )

    respx.post(f"{API}/v1/orders").mock(side_effect=order)


def _baseline_then(body: dict[str, object]):
    pending = [httpx.Response(404), httpx.Response(200, json=body)]

    def respond(_request: httpx.Request) -> httpx.Response:
        return pending.pop(0)

    return respond


def _state(status: str, *, deliveries: int = 2, applied: int = 1) -> dict[str, object]:
    return {
        "status": status,
        "deliveries": deliveries,
        "applied": applied,
        "updated_at": "2026-12-03T18:00:00Z",
    }


def _payment(reference: str, *, status: str = "approved", payment_id: int = 5) -> dict:
    return {
        "id": payment_id,
        "status": status,
        "live_mode": False,
        "external_reference": reference,
        "date_created": "2026-12-03T00:00:00.000+00:00",
    }


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "MP_ACCESS_TOKEN": TEST_TOKEN,
        "MP_WEBHOOK_URL": WEBHOOK,
        "MP_WEBHOOK_SECRET": SECRET,
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
        "GITHUB_STEP_SUMMARY": "",
    }
    env.update(overrides)
    return env


def _stripe_run_env(**overrides: str) -> dict[str, str]:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "WEBHOOK_URL": "https://webhook.test/stripe",
        "STRIPE_WEBHOOK_SECRET": "whsec_test_secret_value_123456",
        "PAYMENT_CANARY_STRIPE_API_VERSION": "2026-11-18.endive",
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "5",
        "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "0.01",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
        "GITHUB_STEP_SUMMARY": "",
    }
    env.update(overrides)
    respx.post("https://webhook.test/stripe").mock(return_value=httpx.Response(204))
    return env
