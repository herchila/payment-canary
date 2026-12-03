"""Stripe webhook signing and delivery.

The `Stripe-Signature` header is `t=<unix seconds>,v1=<hex hmac>` where the MAC
is HMAC-SHA256 over the UTF-8 string `"<timestamp>.<payload>"`, keyed with the
webhook secret exactly as issued (`whsec_...`). That is the scheme implemented
by `stripe.WebhookSignature`.
"""

import hashlib
import hmac
import re
from urllib.parse import urlparse

import httpx

from payment_canary import __version__
from payment_canary.checks.base import CheckFailure

_SIGNATURE = re.compile(r"t=\d+,v1=[0-9a-fA-F]+")


class WebhookConfigError(CheckFailure):
    """The webhook settings cannot be used. The message does not include secrets."""


def sign_webhook_payload(payload: str, secret: str, timestamp: int) -> str:
    """Return a `Stripe-Signature` header for `payload`. Do not log the result."""
    signed = f"{timestamp}.{payload}".encode()
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def require_webhook_secret(secret: str) -> str:
    if not secret:
        raise WebhookConfigError(
            "STRIPE_WEBHOOK_SECRET is empty. Set the webhook signing secret (whsec_...)."
        )
    if not secret.startswith("whsec_") or len(secret) < len("whsec_") + 8 or not secret.isascii():
        raise WebhookConfigError("STRIPE_WEBHOOK_SECRET must be a whsec_ webhook signing secret.")
    if any(char.isspace() for char in secret):
        raise WebhookConfigError("STRIPE_WEBHOOK_SECRET contains whitespace.")
    return secret


def require_http_url(url: str, name: str) -> str:
    if not url:
        raise WebhookConfigError(f"{name} is empty.")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise WebhookConfigError(f"{name} must be an http or https URL.")
    return url


def post_signed_webhook(
    client: httpx.Client,
    url: str,
    payload: str,
    secret: str,
    timestamp: int,
    *,
    attempt: int,
) -> None:
    """POST `payload` once. Raises `CheckFailure` when the response is not 2xx."""
    signature = sign_webhook_payload(payload, secret, timestamp)
    try:
        response = client.post(
            url,
            content=payload.encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Stripe-Signature": signature,
                "User-Agent": f"payment-canary/{__version__}",
            },
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise CheckFailure(
            f"Webhook POST {attempt} failed: {_public_http_error(exc, secret)}"
        ) from exc
    if response.status_code < 200 or response.status_code >= 300:
        raise CheckFailure(f"Webhook POST {attempt} returned HTTP {response.status_code}.")


def _public_http_error(exc: BaseException, secret: str) -> str:
    message = " ".join(str(exc).split())
    if secret:
        message = message.replace(secret, "[redacted]")
    message = _SIGNATURE.sub("t=...,v1=[redacted]", message)
    return message[:300]
