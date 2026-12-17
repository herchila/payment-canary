import secrets
import time
from collections.abc import Callable

import httpx

from payment_canary import __version__
from payment_canary.checks.base import CheckFailure, CheckUnverified
from payment_canary.config import Settings
from payment_canary.events import build_payment_intent_event
from payment_canary.models import CheckResult
from payment_canary.state import fetch_payment_state
from payment_canary.webhooks import (
    _public_http_error,
    require_http_url,
    require_webhook_secret,
    sign_webhook_payload,
)

CHECK_NAME = "stripe.signature_checks"
STALE_SECONDS = 600


def forge_webhook_secret(secret: str) -> str:
    forged = "whsec_wrong_0123456789abcdef"
    return forged if forged != secret else "whsec_wrong_fedcba9876543210"


class StripeSignatureCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        now: Callable[[], float] | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._now = now or time.time
        self._client = client
        self._ref = ""

    def run(self) -> CheckResult:
        started = time.monotonic()
        skipped = unverified = False
        try:
            detail, skipped = self._execute()
            ok = not skipped
        except CheckUnverified as exc:
            detail, ok, unverified = str(exc), False, True
        except CheckFailure as exc:
            detail, ok = str(exc), False
        return CheckResult(
            self.name,
            ok,
            detail,
            max(0.0, time.monotonic() - started),
            skipped,
            unverified,
        )

    def _execute(self) -> tuple[str, bool]:
        hook = self._settings.webhook
        missing = [
            name
            for name, value in (("WEBHOOK_URL", hook.url), ("STRIPE_WEBHOOK_SECRET", hook.secret))
            if not value
        ]
        if missing:
            names = " and ".join(missing)
            return (f"Skipped: {names} is not set, so signature probes were not sent.", True)
        url = require_http_url(hook.url, "WEBHOOK_URL")
        secret = require_webhook_secret(hook.secret)
        if hook.state_url:
            require_http_url(hook.state_url, "STATE_URL")
        fresh = int(self._now())
        suffix = secrets.token_hex(8)
        self._ref = f"pi_canary_sigcheck_{suffix}"
        payload = build_payment_intent_event(
            event_id=f"evt_canary_sigcheck_{suffix}",
            event_type="payment_intent.succeeded",
            payment_intent_id=self._ref,
            status="succeeded",
            created=fresh,
        )
        forged = forge_webhook_secret(secret)
        probes = (
            ("invalid signature", sign_webhook_payload(payload, forged, fresh)),
            ("missing signature", None),
            ("old timestamp", sign_webhook_payload(payload, secret, fresh - STALE_SECONDS)),
        )
        if self._client is not None:
            return self._probe(self._client, url, payload, probes, forged), False
        with httpx.Client(timeout=self._settings.stripe.http_timeout_seconds) as client:
            return self._probe(client, url, payload, probes, forged), False

    def _probe(
        self,
        client: httpx.Client,
        url: str,
        payload: str,
        probes: tuple[tuple[str, str | None], ...],
        forged: str,
    ) -> str:
        before = self._applied(client)
        parts: list[str] = []
        failed = False
        secret = self._settings.webhook.secret
        for label, signature in probes:
            try:
                status = _post(client, url, payload, signature, secret, forged)
            except CheckFailure as exc:
                parts.append(f"{label}: fail ({exc})")
                failed = True
                continue
            ok = 400 <= status <= 499
            parts.append(f"{label}: {'ok' if ok else 'fail'} HTTP {status}")
            failed = failed or not ok
        if before is not None:
            try:
                after = self._applied(client)
            except CheckUnverified as exc:
                if failed:
                    raise CheckFailure(f"{self._ref}: {'; '.join(parts)}; {exc}") from exc
                raise
            if after == before:
                parts.append(f"STATE_URL applied stayed {after}")
            else:
                parts.append(f"STATE_URL applied changed from {before} to {after}")
                failed = True
        detail = f"{self._ref}: " + "; ".join(parts)
        if failed:
            raise CheckFailure(detail)
        return detail

    def _applied(self, client: httpx.Client) -> int | None:
        hook = self._settings.webhook
        if not hook.state_url:
            return None
        return fetch_payment_state(
            client,
            hook.state_url,
            provider="stripe",
            ref=self._ref,
            token=hook.state_token,
            missing_is_zero=True,
        ).applied


def _post(
    client: httpx.Client,
    url: str,
    payload: str,
    signature: str | None,
    secret: str,
    forged: str,
) -> int:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"payment-canary/{__version__}",
    }
    if signature is not None:
        headers["Stripe-Signature"] = signature
    try:
        response = client.post(
            url, content=payload.encode(), headers=headers, follow_redirects=False
        )
    except httpx.HTTPError as exc:
        message = _public_http_error(exc, secret).replace(forged, "[redacted]")
        raise CheckFailure(f"Webhook POST failed: {message}") from exc
    return response.status_code
