"""Verify the lab receiver, not a real app. self-test does not call Stripe."""

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from payment_canary.cli import app

pytestmark = pytest.mark.lab

ROOT = Path(__file__).resolve().parents[1]
SECRET = "whsec_unit_test_secret_value"
TOKEN = "unit-state-token"

runner = CliRunner()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until_ready(port: int, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            error = process.stderr.read().decode() if process.stderr else ""
            raise AssertionError(f"receiver exited {process.returncode}: {error}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.2) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    raise AssertionError("receiver did not accept connections")


def _self_test(monkeypatch: pytest.MonkeyPatch, *, dedup: str):
    """Start the lab receiver and run self-test. The receiver is not a real app."""

    def refuse_stripe(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("self-test called Stripe")

    monkeypatch.setattr("payment_canary.checks.stripe_replay.open_stripe_client", refuse_stripe)
    monkeypatch.setattr(
        "payment_canary.checks.stripe_roundtrip.open_stripe_client",
        refuse_stripe,
    )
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
    try:
        _wait_until_ready(port, process)
        return runner.invoke(
            app,
            ["self-test"],
            env={
                "STRIPE_API_KEY": "",
                "STRIPE_WEBHOOK_SECRET": SECRET,
                "STATE_TOKEN": TOKEN,
                "REPLAY_WEBHOOK_URL": f"http://127.0.0.1:{port}/stripe/webhook",
                "STATE_URL": f"http://127.0.0.1:{port}/state",
                "WEBHOOK_URL": "https://public.example/stripe",
                "SLACK_WEBHOOK_URL": "",
                "MP_ACCESS_TOKEN": "",
                "PAYMENT_CANARY_EVENT_ID": "",
                "PAYMENT_CANARY_PAYMENT_INTENT_ID": "",
                "GITHUB_STEP_SUMMARY": "",
            },
        )
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_self_test_verifies_the_lab_receiver(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the lab receiver, not a real app. The event is delivered once before the replay."""
    result = _self_test(monkeypatch, dedup="1")
    assert result.exit_code == 0, result.output
    assert "stripe.replay: ok —" in result.stdout
    assert "applied increased by 0" in result.stdout
    assert "stripe.out_of_order: ok —" in result.stdout
    assert "Summary: 2 ok, 0 fail" in result.stdout
    assert SECRET not in result.stdout
    assert TOKEN not in result.stdout
    assert "api.stripe.com" not in result.stdout


def test_self_test_dedup_off_fails_an_already_delivered_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the lab receiver, not a real app. Dedup off re-applies the delivered event."""
    result = _self_test(monkeypatch, dedup="0")
    assert result.exit_code == 1, result.output
    assert "stripe.replay: fail —" in result.stdout
    assert "STATE_URL applied increased by 2 during the replay." in result.stdout
    assert "Duplicate processing" in result.stdout
    assert "Lost event" not in result.stdout
    assert "stripe.out_of_order: ok —" in result.stdout


def test_self_test_pre_delivery_does_not_follow_a_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 3xx on the pre-delivery POST fails. The redirect is not followed."""
    flags: list[object] = []
    real_client = httpx.Client

    def spy(*args, **kwargs):
        flags.append(kwargs.get("follow_redirects", "unset"))
        return real_client(*args, **kwargs)

    monkeypatch.setattr("payment_canary.cli.httpx.Client", spy)
    secret = "whsec_redirect_test_value"
    with respx.mock:
        respx.post("https://hooks.test/stripe").mock(
            return_value=httpx.Response(302, headers={"Location": "https://elsewhere.test/hook"})
        )
        result = runner.invoke(
            app,
            ["self-test"],
            env={
                "STRIPE_API_KEY": "",
                "STRIPE_WEBHOOK_SECRET": secret,
                "REPLAY_WEBHOOK_URL": "https://hooks.test/stripe",
                "WEBHOOK_URL": "https://public.example/stripe",
                "STATE_URL": "",
                "STATE_TOKEN": "",
                "SLACK_WEBHOOK_URL": "",
                "MP_ACCESS_TOKEN": "",
                "GITHUB_STEP_SUMMARY": "",
            },
        )
        hosts = [call.request.url.host for call in respx.calls]
    assert result.exit_code == 1, result.output
    assert "self-test: fail —" in result.stdout
    assert "HTTP 302" in result.stdout
    assert "unverified" not in result.stdout
    assert hosts == ["hooks.test"]
    assert flags == [False]
    assert secret not in result.stdout
