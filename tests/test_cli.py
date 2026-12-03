from pathlib import Path

import pytest
import respx
from typer.testing import CliRunner

from payment_canary.cli import app
from tests.stripe_fixtures import RK_LIVE, SK_LIVE, SK_TEST, install

runner = CliRunner()


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
def test_success_exits_zero(args: list[str]) -> None:
    with respx.mock:
        install()
        result = runner.invoke(app, args, env=_env(STRIPE_API_KEY=SK_TEST))

    assert result.exit_code == 0, result.output
    assert result.exception is None
    assert "| stripe.roundtrip | ok |" in result.stdout
    assert "pending_webhooks=0" in result.stdout
    assert "**1 ok, 0 fail**" in result.stdout


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
@pytest.mark.parametrize("api_key", [SK_LIVE, RK_LIVE])
def test_live_keys_exit_nonzero_without_calling_stripe(args: list[str], api_key: str) -> None:
    with respx.mock:
        install()
        result = runner.invoke(app, args, env=_env(STRIPE_API_KEY=api_key))
        assert respx.calls.call_count == 0

    assert result.exit_code == 1
    assert "rechazada" in result.stdout
    assert api_key not in result.stdout
    assert "| stripe.roundtrip | fail |" in result.stdout


@pytest.mark.parametrize("args", [["run"], ["stripe", "roundtrip"]])
def test_failed_payment_exits_nonzero(args: list[str]) -> None:
    with respx.mock:
        install(confirmed_status="canceled")
        result = runner.invoke(app, args, env=_env())

    assert result.exit_code == 1
    assert "no quedó succeeded" in result.stdout
    assert "canceled" in result.stdout


def test_missing_key_exits_nonzero() -> None:
    with respx.mock:
        result = runner.invoke(app, ["run"], env=_env(STRIPE_API_KEY=""))
        assert respx.calls.call_count == 0
    assert result.exit_code == 1
    assert "vacía" in result.stdout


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
    summary.write_text("antes\n", encoding="utf-8")
    with respx.mock:
        install()
        result = runner.invoke(
            app,
            ["run"],
            env=_env(GITHUB_STEP_SUMMARY=str(summary)),
        )
    assert result.exit_code == 0, result.output
    assert "stripe.roundtrip" not in result.stdout
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("antes\n")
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
