"""Mercado Pago webhook signature.

`x-signature` is `ts=<unix seconds>,v1=<hex>` where `v1` is HMAC-SHA256 over the
UTF-8 manifest `id:<data.id>;request-id:<x-request-id>;ts:<ts>;`, keyed with the
webhook secret. An alphanumeric `data.id` is lowercased, which is the form
Mercado Pago's validator expects. The secret and the `v1` value are not logged.
"""

import hashlib
import hmac
import json
import re

import httpx

from payment_canary import __version__
from payment_canary.checks.base import CheckFailure
from payment_canary.mp_http import public_mp_error

_SIGNATURE = re.compile(r"ts=\d+,v1=[0-9a-fA-F]+")


class MpWebhookConfigError(CheckFailure):
    """The Mercado Pago webhook settings cannot be used. The message has no secret."""


def normalize_data_id(data_id: str) -> str:
    if any(char.isalpha() for char in data_id):
        return data_id.lower()
    return data_id


def manifest(data_id: str, request_id: str, timestamp: int) -> str:
    return f"id:{normalize_data_id(data_id)};request-id:{request_id};ts:{timestamp};"


def sign_notification(data_id: str, request_id: str, timestamp: int, secret: str) -> str:
    """Return the `x-signature` header. Do not log the result."""
    digest = hmac.new(
        secret.encode("utf-8"),
        manifest(data_id, request_id, timestamp).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"ts={timestamp},v1={digest}"


def require_mp_webhook_secret(secret: str) -> str:
    if not secret:
        raise MpWebhookConfigError(
            "MP_WEBHOOK_SECRET is empty. Set the Mercado Pago webhook secret."
        )
    if not secret.isascii() or any(char.isspace() for char in secret) or len(secret) < 8:
        raise MpWebhookConfigError(
            "MP_WEBHOOK_SECRET must be at least 8 characters with no spaces."
        )
    return secret


def build_notification(payment_id: str) -> str:
    """JSON body of a payment notification. `data.id` is the payment id."""
    data_id = normalize_data_id(payment_id)
    body = {
        "action": "payment.updated",
        "api_version": "v1",
        "data": {"id": data_id},
        "id": data_id,
        "live_mode": False,
        "type": "payment",
    }
    return json.dumps(body, separators=(",", ":"), sort_keys=True)


def post_signed_notification(
    client: httpx.Client,
    url: str,
    payload: str,
    *,
    data_id: str,
    request_id: str,
    timestamp: int,
    secret: str,
    attempt: int,
) -> None:
    signature = sign_notification(data_id, request_id, timestamp, secret)
    if not _SIGNATURE.fullmatch(signature):
        raise CheckFailure("Refusing to send a malformed x-signature header.")
    try:
        response = client.post(
            url,
            content=payload.encode("utf-8"),
            params={"data.id": normalize_data_id(data_id)},
            headers={
                "Content-Type": "application/json",
                "User-Agent": f"payment-canary/{__version__}",
                "x-request-id": request_id,
                "x-signature": signature,
            },
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise CheckFailure(
            f"Mercado Pago webhook POST {attempt} failed: {public_mp_error(exc, secret)}"
        ) from exc
    if response.status_code < 200 or response.status_code >= 300:
        raise CheckFailure(
            f"Mercado Pago webhook POST {attempt} returned HTTP {response.status_code}."
        )
