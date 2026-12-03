"""CLI de payment-canary."""

import os
import sys

import typer

from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.config import ConfigError, Settings
from payment_canary.models import CheckResult
from payment_canary.reporting import emit_report, render_markdown
from payment_canary.runner import run_checks

app = typer.Typer(
    name="payment-canary",
    help="Canario de pagos para CI.",
    no_args_is_help=True,
    add_completion=False,
)
stripe_app = typer.Typer(
    help="Checks de Stripe.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(stripe_app, name="stripe")


def _settings() -> Settings:
    try:
        return Settings.from_env()
    except ConfigError as exc:
        _report_config_error(exc)
        raise typer.Exit(code=1) from exc


def _report_config_error(exc: ConfigError) -> None:
    report = render_markdown(
        [
            CheckResult(
                name="config",
                ok=False,
                detail=str(exc),
                duration_seconds=0.0,
            )
        ]
    )
    try:
        emit_report(report, env=os.environ, stdout=sys.stdout)
    except OSError as write_error:
        sys.stderr.write(f"No se pudo escribir el reporte en GITHUB_STEP_SUMMARY: {write_error}\n")
        sys.stdout.write(report)
    typer.echo(str(exc), err=True)


@stripe_app.command("roundtrip")
def stripe_roundtrip() -> None:
    """Crea y confirma un PaymentIntent de test y espera pending_webhooks=0."""
    settings = _settings()
    code = run_checks(settings, checks=[StripeRoundtripCheck(settings.stripe)])
    raise typer.Exit(code=code)


@app.command("run")
def run() -> None:
    """Corre todos los checks disponibles."""
    settings = _settings()
    code = run_checks(settings)
    raise typer.Exit(code=code)
