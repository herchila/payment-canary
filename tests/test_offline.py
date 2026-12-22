"""Offline run against the lab receiver, not a real app. No provider API calls."""

import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from typer.testing import CliRunner

from payment_canary.cli import app
from tests.stripe_fixtures import SK_TEST

pytestmark = pytest.mark.lab

ROOT = Path(__file__).resolve().parents[1]
SECRET = "whsec_offline_test_secret_value"
TOKEN = "offline-state-token"
MP_TOKEN = "TEST-offline-must-not-print"
runner = CliRunner()
_REF = re.compile(r"for (pi_[A-Za-z0-9_]+)")
_PROVIDER_HOSTS = {"api.stripe.com", "api.mercadopago.com"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_http(port: int) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.2) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    raise AssertionError("server did not accept connections")


def _guard_provider_http(monkeypatch: pytest.MonkeyPatch) -> None:
    real = httpx.Client.send

    def guarded(self, request, *args, **kwargs):
        if request.url.host in _PROVIDER_HOSTS:
            raise AssertionError(f"offline called {request.url.host}")
        return real(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", guarded)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("offline opened a provider API client")

    for target in (
        "payment_canary.stripe_api.open_stripe_client",
        "payment_canary.checks.stripe_replay.open_stripe_client",
        "payment_canary.checks.stripe_roundtrip.open_stripe_client",
        "payment_canary.checks.stripe_failed_deliveries.open_stripe_client",
        "payment_canary.checks.stripe_drift.open_stripe_client",
        "payment_canary.mp_http.open_mp_client",
        "payment_canary.checks.mp_roundtrip.open_mp_client",
        "payment_canary.checks.mp_reconcile.open_mp_client",
    ):
        monkeypatch.setattr(target, refuse)


def _receiver(dedup: str) -> tuple[int, subprocess.Popen[bytes]]:
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "receiver.app:app",
            "--app-dir",
            "examples",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env={
            **os.environ,
            "STRIPE_WEBHOOK_SECRET": SECRET,
            "STATE_TOKEN": TOKEN,
            "RECEIVER_DEDUP": dedup,
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            error = process.stderr.read().decode() if process.stderr else ""
            raise AssertionError(f"receiver exited {process.returncode}: {error}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.2) as response:
                if response.status == 200:
                    return port, process
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    process.terminate()
    raise AssertionError("receiver did not accept connections")


def _offline_env(port: int, **overrides: str) -> dict[str, str]:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "MP_ACCESS_TOKEN": MP_TOKEN,
        "STRIPE_WEBHOOK_SECRET": SECRET,
        "STATE_TOKEN": TOKEN,
        "WEBHOOK_URL": f"http://127.0.0.1:{port}/stripe/webhook",
        "REPLAY_WEBHOOK_URL": f"http://127.0.0.1:{port}/stripe/webhook",
        "STATE_URL": f"http://127.0.0.1:{port}/state",
        "SLACK_WEBHOOK_URL": "",
        "GITHUB_STEP_SUMMARY": "",
        "PAYMENT_CANARY_EVENT_ID": "",
        "PAYMENT_CANARY_PAYMENT_INTENT_ID": "",
        "PAYMENT_CANARY_OFFLINE": "",
    }
    env.update(overrides)
    return env


def _invoke(port: int, args: list[str], **overrides: str):
    return runner.invoke(app, args, env=_offline_env(port, **overrides))


def _assert_secrets_hidden(output: str) -> None:
    assert SECRET not in output
    assert TOKEN not in output
    assert SK_TEST not in output
    assert MP_TOKEN not in output
    assert "v1=" not in output
    assert "whsec_" not in output


def test_offline_passes_against_the_lab_receiver_with_dedup_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _guard_provider_http(monkeypatch)
    port, process = _receiver("1")
    try:
        result = _invoke(port, ["run", "--offline"])
    finally:
        process.terminate()
        process.wait(timeout=10)
    assert result.exit_code == 0, result.output
    assert "Offline run: synthetic events signed locally." in result.stdout
    assert "stripe.replay: ok —" in result.stdout
    assert "stripe.concurrent_replay: ok —" in result.stdout
    assert "stripe.out_of_order: ok —" in result.stdout
    assert "stripe.signature_checks: ok —" in result.stdout
    assert "stripe.roundtrip: skipped — Not tested: offline mode does not call Stripe." in (
        result.stdout
    )
    assert "stripe.failed_deliveries: skipped —" in result.stdout
    assert "stripe.drift: skipped —" in result.stdout
    assert "stripe.roundtrip: ok" not in result.stdout
    assert "mp.roundtrip: skipped — Not tested: offline mode does not call Mercado Pago." in (
        result.stdout
    )
    _assert_secrets_hidden(result.output)


def test_offline_fails_when_lab_dedup_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    _guard_provider_http(monkeypatch)
    port, process = _receiver("0")
    try:
        result = _invoke(port, ["run"], PAYMENT_CANARY_OFFLINE="1")
    finally:
        process.terminate()
        process.wait(timeout=10)
    assert result.exit_code == 1, result.output
    assert "stripe.replay: fail —" in result.stdout
    assert "Duplicate processing" in result.stdout
    _assert_secrets_hidden(result.output)


def test_offline_does_not_call_provider_apis_when_keys_are_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _guard_provider_http(monkeypatch)
    port, process = _receiver("1")
    try:
        result = _invoke(port, ["run", "--offline"])
    finally:
        process.terminate()
        process.wait(timeout=10)
    assert result.exit_code == 0, result.output
    assert "api.stripe.com" not in result.stdout
    assert "api.mercadopago.com" not in result.stdout


def test_two_offline_runs_against_persistent_lab_state_use_fresh_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _guard_provider_http(monkeypatch)
    port, process = _receiver("1")
    try:
        first = _invoke(port, ["run", "--offline"])
        second = _invoke(port, ["run", "--offline"])
        refs = []
        for result in (first, second):
            assert result.exit_code == 0, result.output
            found = _REF.findall(result.stdout)
            assert len(set(found)) >= 3
            refs.append(set(found))
            for ref in found:
                response = httpx.get(
                    f"http://127.0.0.1:{port}/state",
                    params={"provider": "stripe", "ref": ref},
                    headers={"Authorization": f"Bearer {TOKEN}"},
                )
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["applied"] >= 1
                assert body["deliveries"] >= 1
        assert refs[0].isdisjoint(refs[1])
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_offline_signature_checks_fail_when_forged_signatures_are_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _guard_provider_http(monkeypatch)
    fake = FastAPI()

    @fake.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @fake.post("/stripe/webhook")
    def webhook() -> dict[str, bool]:
        return {"ok": True}

    @fake.get("/state")
    def state() -> dict[str, object]:
        return {
            "status": "succeeded",
            "deliveries": 3,
            "applied": 1,
            "updated_at": "2026-12-22T00:00:00Z",
        }

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_http(port)
        result = _invoke(port, ["run", "--offline"])
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    assert result.exit_code == 1, result.output
    assert "stripe.signature_checks: fail —" in result.stdout
    assert "invalid signature: fail HTTP 200" in result.stdout
    _assert_secrets_hidden(result.output)


def test_default_run_is_unchanged_and_offline_without_state_url_is_not_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = runner.invoke(
        app,
        ["run"],
        env={
            "STRIPE_API_KEY": "",
            "MP_ACCESS_TOKEN": "",
            "PAYMENT_CANARY_OFFLINE": "0",
            "GITHUB_STEP_SUMMARY": "",
        },
    )
    assert result.exit_code == 1
    assert "STRIPE_API_KEY is required when Stripe checks run." in result.stdout
    assert "Offline run:" not in result.stdout

    _guard_provider_http(monkeypatch)
    port, process = _receiver("1")
    try:
        offline = _invoke(port, ["run", "--offline"], STATE_URL="")
    finally:
        process.terminate()
        process.wait(timeout=10)
    assert "STATE_URL is not set, so the business effect was not verified." in offline.stdout
    assert "stripe.replay: unverified —" in offline.stdout
    assert "stripe.replay: ok —" not in offline.stdout
    assert "idempotency is unverified" in offline.stdout
    _assert_secrets_hidden(offline.output)


def test_offline_cli_flag_overrides_env_zero_and_rejects_shared_payment_ids() -> None:
    port, process = _receiver("1")
    try:
        flagged = _invoke(port, ["run", "--offline"], PAYMENT_CANARY_OFFLINE="0")
        shared = _invoke(
            port,
            ["run", "--offline"],
            PAYMENT_CANARY_PAYMENT_INTENT_ID="pi_shared",
            PAYMENT_CANARY_REPLAY_PAYMENT_INTENT_ID="pi_shared",
            PAYMENT_CANARY_CONCURRENT_REPLAY_PAYMENT_INTENT_ID="pi_other",
        )
        blocked = _invoke(port, ["run", "--offline"], PAYMENT_CANARY_EVENT_ID="evt_from_stripe")
        bad = runner.invoke(
            app,
            ["run"],
            env={"PAYMENT_CANARY_OFFLINE": "maybe", "GITHUB_STEP_SUMMARY": ""},
        )
    finally:
        process.terminate()
        process.wait(timeout=10)
    assert flagged.exit_code == 0, flagged.output
    assert "Offline run:" in flagged.stdout
    assert shared.exit_code == 1
    assert "must be distinct" in shared.stdout + (shared.stderr or "")
    assert blocked.exit_code == 1
    assert "PAYMENT_CANARY_EVENT_ID" in blocked.stdout + (blocked.stderr or "")
    assert bad.exit_code == 1
    assert "PAYMENT_CANARY_OFFLINE must be 1 or 0" in bad.stdout + (bad.stderr or "")
