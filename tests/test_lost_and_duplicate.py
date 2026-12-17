"""Handlers that ack a webhook and then lose it, or apply it twice.

These tests fail when that outcome is described with the other label, and when
skipped or unverified checks are missing from the summary. Exit codes stay.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from payment_canary.catalog import RunCatalog
from payment_canary.checks.mp_replay import MercadoPagoReplayCheck
from payment_canary.checks.stripe_replay import StripeAppReplayCheck, StripeReplayCheck
from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.runner import run_checks
from tests.stripe_fixtures import SK_TEST, event

SECRET = "whsec_test_secret_value_123456"
MP_SECRET = "mp-webhook-secret-value"
TOKEN = "state-token-value-123456"


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _App:
    """Every POST is HTTP 200. applied moves only as the bug specifies."""

    def __init__(self, *, per_post: int = 0, deliveries: int = 0, applied: int = 0) -> None:
        self.per_post = per_post
        self.deliveries = deliveries
        self.applied = applied
        self.posts = 0
        self.final_applied: int | None = None
        self._lock = threading.Lock()

    def body(self) -> bytes:
        with self._lock:
            payload = {
                "status": "succeeded",
                "deliveries": self.deliveries,
                "applied": self.applied,
                "updated_at": "2026-12-17T00:00:00Z",
            }
        return json.dumps(payload).encode()

    def acknowledge(self) -> None:
        with self._lock:
            self.posts += 1
            self.deliveries += 1
            self.applied = (
                self.final_applied
                if self.final_applied is not None
                else (self.applied + self.per_post)
            )


def _serve(app: _App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            raw = app.body()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length:
                self.rfile.read(length)
            app.acknowledge()
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}/hook"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _run(provider: str, url: str):
    clock = _Clock()
    if provider == "stripe":
        settings = Settings.from_env(
            {
                "STRIPE_API_KEY": SK_TEST,
                "WEBHOOK_URL": url,
                "STRIPE_WEBHOOK_SECRET": SECRET,
                "STATE_URL": url,
                "STATE_TOKEN": TOKEN,
                "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
            }
        )
        payload = json.dumps(event(event_id="evt_lost", payment_id="pi_test_123"))
        catalog = RunCatalog(event_payload=payload, payment_intent_id="pi_test_123")
        return StripeReplayCheck(settings, catalog=catalog, clock=clock).run()
    settings = Settings.from_env(
        {
            "MP_ACCESS_TOKEN": "TEST-1234567890abcdef",
            "MP_WEBHOOK_URL": url,
            "MP_WEBHOOK_SECRET": MP_SECRET,
            "MP_PAYMENT_ID": "4242",
            "MP_EXTERNAL_REFERENCE": "payment-canary-lost",
            "STATE_URL": url,
            "STATE_TOKEN": TOKEN,
            "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
        }
    )
    return MercadoPagoReplayCheck(settings, clock=clock).run()


def _secrets_stay_out(detail: str) -> None:
    assert SECRET not in detail
    assert MP_SECRET not in detail
    assert TOKEN not in detail
    assert "v1=" not in detail


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
def test_handler_that_returns_200_without_applying_is_a_lost_event(provider: str) -> None:
    app = _App(per_post=0)
    for url in _serve(app):
        result = _run(provider, url)
    assert app.posts == 2 and app.deliveries == 2 and app.applied == 0
    assert result.ok is False and result.status == "fail" and result.unverified is False
    assert "Lost event" in result.detail
    assert "applied=0" in result.detail
    assert "acknowledged the webhook without applying" in result.detail
    assert "Duplicate processing" not in result.detail
    _secrets_stay_out(result.detail)


@pytest.mark.parametrize("provider", ["stripe", "mercadopago"])
def test_handler_that_applies_twice_is_duplicate_processing(provider: str) -> None:
    app = _App(per_post=1)
    for url in _serve(app):
        result = _run(provider, url)
    assert app.posts == 2 and app.applied == 2
    assert result.ok is False and result.status == "fail"
    assert "Duplicate processing" in result.detail
    assert "applied multiple times" in result.detail
    assert "applied=2" in result.detail
    assert "Lost event" not in result.detail
    _secrets_stay_out(result.detail)


def test_app_replay_labels_applied_zero_and_applied_two() -> None:
    payload = json.dumps(event(event_id="evt_app", payment_id="pi_test_123"))
    catalog = RunCatalog(event_payload=payload, payment_intent_id="pi_test_123")

    def run(final: int):
        app = _App(deliveries=1, applied=1)
        app.final_applied = final
        for url in _serve(app):
            settings = Settings.from_env(
                {
                    "STRIPE_API_KEY": SK_TEST,
                    "WEBHOOK_URL": url,
                    "STRIPE_WEBHOOK_SECRET": SECRET,
                    "STATE_URL": url,
                    "STATE_TOKEN": TOKEN,
                    "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
                    "PAYMENT_CANARY_TIMEOUT_SECONDS": "2",
                    "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "1",
                }
            )
            result = StripeAppReplayCheck(settings, catalog=catalog, clock=_Clock()).run()
        return app, result

    lost_app, lost = run(0)
    assert lost_app.posts == 1 and lost_app.applied == 0 and lost.status == "fail"
    assert "Lost event" in lost.detail and "Duplicate processing" not in lost.detail
    _secrets_stay_out(lost.detail)

    dup_app, duplicated = run(2)
    assert dup_app.posts == 1 and dup_app.applied == 2
    assert "Duplicate processing" in duplicated.detail and "applied=2" in duplicated.detail
    assert "Lost event" not in duplicated.detail


def test_untested_checks_are_counted_and_do_not_change_the_exit_code(tmp_path) -> None:
    class _Ok:
        name = "stripe.drift"

        def run(self) -> CheckResult:
            return CheckResult(self.name, True, "versions match", 0.1)

    class _Skip:
        name = "stripe.out_of_order"

        def run(self) -> CheckResult:
            return CheckResult(
                self.name, False, "Skipped: STATE_URL is not set.", 0.0, skipped=True
            )

    class _Unverified:
        name = "mp.replay"

        def run(self) -> CheckResult:
            return CheckResult(self.name, False, "idempotency is unverified", 0.1, unverified=True)

    class _Fail:
        name = "stripe.replay"

        def run(self) -> CheckResult:
            return CheckResult(self.name, False, "boom", 0.1)

    summary = tmp_path / "summary.md"
    output = _Buffer()
    code = run_checks(
        Settings.from_env({}),
        checks=[_Ok(), _Skip(), _Unverified()],
        env={"GITHUB_STEP_SUMMARY": str(summary)},
        stdout=output,
    )
    text = output.getvalue()
    assert code == 0
    assert "Summary: 1 ok, 0 fail, 2 not tested (1 skipped, 1 unverified)" in text
    assert "**1 ok, 0 fail, 2 not tested (1 skipped, 1 unverified)**" in summary.read_text()

    failed = _Buffer()
    code = run_checks(Settings.from_env({}), checks=[_Fail(), _Skip()], env={}, stdout=failed)
    assert code == 1
    assert "Summary: 0 ok, 1 fail, 1 not tested (1 skipped)" in failed.getvalue()


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
