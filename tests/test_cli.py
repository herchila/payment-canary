from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from payment_canary.cli import app
from tests.stripe_fixtures import (
    RK_LIVE,
    SK_LIVE,
    SK_TEST,
    event,
    install,
    mock_webhook_signature_gate,
    webhook_endpoint,
)

WEBHOOK_URL = "https://webhook.test/stripe"
WEBHOOK_SECRET = "whsec_test_secret_value_123456"

runner = CliRunner()


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
def test_success_exits_zero(args: list[str]) -> None:
    env = _env(STRIPE_API_KEY=SK_TEST)
    with respx.mock:
        install()
        if args == ["run"]:
            env["WEBHOOK_URL"] = WEBHOOK_URL
            env["STRIPE_WEBHOOK_SECRET"] = WEBHOOK_SECRET
            env["PAYMENT_CANARY_STRIPE_API_VERSION"] = "2026-11-18.endive"
            mock_webhook_signature_gate(WEBHOOK_URL, WEBHOOK_SECRET)
        result = runner.invoke(app, args, env=env)

    assert result.exit_code == 0, result.output
    assert result.exception is None
    assert "stripe.roundtrip: ok —" in result.stdout
    assert "pending_webhooks=0" in result.stdout
    if args == ["run"]:
        assert "stripe.concurrent_replay: unverified —" in result.stdout
        assert "stripe.replay: unverified —" in result.stdout
        assert "stripe.out_of_order: skipped —" in result.stdout
        assert "stripe.failed_deliveries: ok —" in result.stdout
        assert "stripe.drift: ok —" in result.stdout
        assert "stripe.signature_checks: ok —" in result.stdout
        assert "idempotency is unverified" in result.stdout
        assert "2 unverified" in result.stdout
    else:
        assert "Summary: 1 ok, 0 fail" in result.stdout


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
@pytest.mark.parametrize("api_key", [SK_LIVE, RK_LIVE])
def test_live_keys_do_not_create_a_payment(args: list[str], api_key: str) -> None:
    with respx.mock:
        install()
        result = runner.invoke(app, args, env=_env(STRIPE_API_KEY=api_key))
        posts = [call for call in respx.calls if call.request.method == "POST"]

    assert result.exit_code == 1
    assert posts == []
    assert respx.calls.call_count == 0
    assert "stripe.key: fail —" in result.stdout
    assert "rejected" in result.stdout
    assert "stripe.roundtrip" not in result.stdout
    assert api_key not in result.stdout
    assert api_key.replace("Bearer ", "").replace("bearer ", "").strip() not in result.output


def test_roundtrip_command_passes_webhook_url() -> None:
    """A failed delivery on WEBHOOK_URL fails only when that URL is passed through."""

    def _retrieve(_request: httpx.Request) -> httpx.Response:
        body = event(pending_webhooks=0)
        body["webhook_deliveries"] = [
            {"webhook_endpoint": "we_receiver", "status": "failed"},
        ]
        return httpx.Response(200, json=body)

    with respx.mock:
        install(
            retrieve_callback=_retrieve,
            endpoints=[
                webhook_endpoint("we_receiver", url=WEBHOOK_URL),
                webhook_endpoint("we_other", url="https://other.test/hook"),
            ],
        )
        result = runner.invoke(
            app,
            ["stripe", "roundtrip"],
            env=_env(WEBHOOK_URL=WEBHOOK_URL),
        )

    assert result.exit_code == 1, result.output
    assert "we_receiver" in result.stdout
    assert "failed" in result.stdout
    assert SK_TEST not in result.stdout


def test_drift_command_rejects_a_restricted_live_key_before_http() -> None:
    with respx.mock:
        result = runner.invoke(
            app,
            ["stripe", "drift"],
            env=_env(
                STRIPE_API_KEY=RK_LIVE,
                PAYMENT_CANARY_STRIPE_API_VERSION="2026-11-18.endive",
                WEBHOOK_URL=WEBHOOK_URL,
            ),
        )
        assert respx.calls.call_count == 0
    assert result.exit_code == 1
    assert "stripe.key: fail —" in result.stdout
    assert "rk_live_" in result.stdout
    assert RK_LIVE not in result.output


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
def test_failed_payment_exits_nonzero(args: list[str]) -> None:
    with respx.mock:
        install(confirmed_status="canceled")
        result = runner.invoke(app, args, env=_env())

    assert result.exit_code == 1
    assert "did not succeed" in result.stdout
    assert "canceled" in result.stdout


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
def test_stripe_run_without_a_key_fails_clearly(args: list[str]) -> None:
    """A Stripe run with no key fails before HTTP and does not print secrets."""
    webhook_secret = "whsec_negative_must_not_print"
    state_token = "state-token-must-not-print"
    mp_token = "TEST-must-not-print-abcdef"
    with respx.mock:
        result = runner.invoke(
            app,
            args,
            env=_env(
                STRIPE_API_KEY="",
                STRIPE_WEBHOOK_SECRET=webhook_secret,
                STATE_TOKEN=state_token,
                WEBHOOK_URL=WEBHOOK_URL,
                MP_ACCESS_TOKEN="" if args == ["run"] else mp_token,
            ),
        )
        assert respx.calls.call_count == 0
    assert result.exit_code == 1
    assert "STRIPE_API_KEY is required when Stripe checks run." in result.stdout
    assert "It is empty." in result.stdout
    assert webhook_secret not in result.output
    assert state_token not in result.output
    assert mp_token not in result.output


def test_invalid_amount_exits_nonzero() -> None:
    result = runner.invoke(
        app,
        ["stripe", "roundtrip"],
        env=_env(PAYMENT_CANARY_AMOUNT="nope"),
    )
    assert result.exit_code == 1
    assert "PAYMENT_CANARY_AMOUNT" in result.stdout + (result.stderr or "")


def test_summary_file_receives_the_report(tmp_path: Path) -> None:
    summary = tmp_path / "step.md"
    summary.write_text("earlier\n", encoding="utf-8")
    with respx.mock:
        install()
        mock_webhook_signature_gate(WEBHOOK_URL, WEBHOOK_SECRET)
        result = runner.invoke(
            app,
            ["run"],
            env=_env(
                GITHUB_STEP_SUMMARY=str(summary),
                WEBHOOK_URL=WEBHOOK_URL,
                STRIPE_WEBHOOK_SECRET=WEBHOOK_SECRET,
                PAYMENT_CANARY_STRIPE_API_VERSION="2026-11-18.endive",
            ),
        )
    assert result.exit_code == 0, result.output
    assert "stripe.roundtrip: ok —" in result.stdout
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("earlier\n")
    assert "| stripe.roundtrip | ok |" in text


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "5",
        "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "0.01",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
        "GITHUB_STEP_SUMMARY": "",
    }
    env.update(overrides)
    return env
