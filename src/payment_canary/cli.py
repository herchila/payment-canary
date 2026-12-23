"""payment-canary command line."""

import os
import sys
import time

import httpx
import typer

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure
from payment_canary.checks.mp_reconcile import MercadoPagoReconcileCheck
from payment_canary.checks.mp_replay import MercadoPagoReplayCheck
from payment_canary.checks.mp_roundtrip import MercadoPagoRoundtripCheck
from payment_canary.checks.stripe_concurrent_replay import StripeConcurrentReplayCheck
from payment_canary.checks.stripe_drift import StripeDriftCheck
from payment_canary.checks.stripe_failed_deliveries import StripeFailedDeliveriesCheck
from payment_canary.checks.stripe_out_of_order import StripeOutOfOrderCheck
from payment_canary.checks.stripe_replay import StripeReplayCheck, replay_check
from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.checks.stripe_signature import StripeSignatureCheck
from payment_canary.config import ConfigError, Settings
from payment_canary.events import build_payment_intent_event
from payment_canary.models import CheckResult
from payment_canary.offline import build_offline_checks, offline_banner
from payment_canary.reporting import emit_report, render_log
from payment_canary.runner import run_checks
from payment_canary.webhooks import post_signed_webhook, require_http_url, require_webhook_secret

_SELF_TEST_REPLAY_PAYMENT = "pi_canary_selftest_replay"
_SELF_TEST_ORDER_PAYMENT = "pi_canary_selftest_order"

app = typer.Typer(
    name="payment-canary",
    help="Payment canary for CI.",
    no_args_is_help=True,
    add_completion=False,
)
stripe_app = typer.Typer(
    help="Stripe checks.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(stripe_app, name="stripe")
mp_app = typer.Typer(
    help="Mercado Pago checks.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(mp_app, name="mp")


def _settings() -> Settings:
    try:
        return Settings.from_env()
    except ConfigError as exc:
        _report_config_error(exc)
        raise typer.Exit(code=1) from exc


def _report_config_error(exc: ConfigError) -> None:
    results = [
        CheckResult(
            name="config",
            ok=False,
            detail=str(exc),
            duration_seconds=0.0,
        )
    ]
    try:
        emit_report(results, env=os.environ, stdout=sys.stdout)
    except OSError as write_error:
        sys.stderr.write(f"Could not write the report to GITHUB_STEP_SUMMARY: {write_error}\n")
        sys.stdout.write(f"config: fail — {exc}\n  error: {exc}\n")
    typer.echo(str(exc), err=True)


@stripe_app.command("roundtrip")
def stripe_roundtrip() -> None:
    """Create and confirm a test PaymentIntent and wait until pending_webhooks is 0."""
    settings = _settings()
    code = run_checks(
        settings,
        checks=[
            StripeRoundtripCheck(
                settings.stripe,
                webhook_url=settings.webhook.url,
            )
        ],
    )
    raise typer.Exit(code=code)


@stripe_app.command("replay")
def stripe_replay() -> None:
    """Sign one event and POST it twice to the webhook."""
    settings = _settings()
    code = run_checks(settings, checks=[replay_check(settings)])
    raise typer.Exit(code=code)


@stripe_app.command("concurrent-replay")
def stripe_concurrent_replay() -> None:
    """POST one signed event N times at once and read STATE_URL."""
    settings = _settings()
    code = run_checks(settings, checks=[StripeConcurrentReplayCheck(settings)])
    raise typer.Exit(code=code)


@stripe_app.command("out-of-order")
def stripe_out_of_order() -> None:
    """POST PaymentIntent events in reverse order and check STATE_URL."""
    settings = _settings()
    code = run_checks(settings, checks=[StripeOutOfOrderCheck(settings)])
    raise typer.Exit(code=code)


@stripe_app.command("failed-deliveries")
def stripe_failed_deliveries() -> None:
    """Fail when a webhook delivery from the last 24h failed or is overdue."""
    settings = _settings()
    code = run_checks(settings, checks=[StripeFailedDeliveriesCheck(settings)])
    raise typer.Exit(code=code)


@stripe_app.command("drift")
def stripe_drift() -> None:
    """Fail when a webhook endpoint api_version differs from the pinned value."""
    settings = _settings()
    code = run_checks(settings, checks=[StripeDriftCheck(settings)])
    raise typer.Exit(code=code)


@stripe_app.command("signature-checks")
def stripe_signature_checks() -> None:
    """POST a synthetic event with a bad, missing, and stale signature."""
    settings = _settings()
    code = run_checks(settings, checks=[StripeSignatureCheck(settings)])
    raise typer.Exit(code=code)


@mp_app.command("roundtrip")
def mp_roundtrip() -> None:
    """Create an approved Mercado Pago test payment with a unique external_reference."""
    settings = _settings()
    code = run_checks(settings, checks=[MercadoPagoRoundtripCheck(settings)])
    raise typer.Exit(code=code)


@mp_app.command("replay")
def mp_replay() -> None:
    """Sign one Mercado Pago notification and POST it twice to the webhook."""
    settings = _settings()
    code = run_checks(settings, checks=[MercadoPagoReplayCheck(settings)])
    raise typer.Exit(code=code)


@mp_app.command("reconcile")
def mp_reconcile() -> None:
    """Match payments from the last 24 hours against STATE_URL."""
    settings = _settings()
    code = run_checks(settings, checks=[MercadoPagoReconcileCheck(settings)])
    raise typer.Exit(code=code)


@app.command("run")
def run(
    offline: bool = typer.Option(
        False,
        "--offline",
        help="Sign synthetic events locally. Do not call Stripe or Mercado Pago.",
    ),
) -> None:
    """Run every available check. Mercado Pago checks run only when MP_ACCESS_TOKEN is set."""
    settings = _settings()
    if offline or settings.offline:
        try:
            checks = build_offline_checks(settings)
        except ConfigError as exc:
            _report_config_error(exc)
            raise typer.Exit(code=1) from exc
        code = run_checks(settings, checks=checks, banner=offline_banner(settings))
    else:
        code = run_checks(settings)
    raise typer.Exit(code=code)


def _deliver_self_test_event(settings: Settings, payload: str, timestamp: int) -> None:
    """Deliver the replay event once, so the check replays an event already applied."""
    webhook = settings.webhook
    url = require_http_url(webhook.replay_url, webhook.replay_url_name())
    secret = require_webhook_secret(webhook.secret)
    with httpx.Client(
        timeout=settings.stripe.http_timeout_seconds,
        follow_redirects=False,
    ) as client:
        post_signed_webhook(client, url, payload, secret, timestamp, attempt=1)


@app.command("self-test")
def self_test() -> None:
    """Post synthetic signed events and read STATE_URL. Does not call Stripe."""
    settings = _settings()
    created = int(time.time())
    payload = build_payment_intent_event(
        event_id="evt_canary_selftest_replay",
        event_type="payment_intent.succeeded",
        payment_intent_id=_SELF_TEST_REPLAY_PAYMENT,
        status="succeeded",
        created=created,
    )
    catalog = RunCatalog(event_payload=payload, payment_intent_id=_SELF_TEST_ORDER_PAYMENT)
    try:
        _deliver_self_test_event(settings, payload, created)
    except CheckFailure as exc:
        sys.stdout.write(f"self-test: fail — {exc}\n")
        raise typer.Exit(code=1) from exc
    checks = [
        StripeReplayCheck(settings, catalog=catalog, now=lambda: float(created)),
        StripeOutOfOrderCheck(settings, catalog=catalog, now=lambda: float(created)),
    ]
    results = [check.run() for check in checks]
    try:
        emit_report(results, env=os.environ, stdout=sys.stdout)
    except OSError as write_error:
        sys.stderr.write(f"Could not write the report to GITHUB_STEP_SUMMARY: {write_error}\n")
        sys.stdout.write(render_log(results))
        raise typer.Exit(code=1) from write_error
    if any(result.status != "ok" for result in results):
        raise typer.Exit(code=1)
