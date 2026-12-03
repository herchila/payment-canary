"""HTTP helpers for the Mercado Pago API. Tokens and card data are redacted."""

import re

import httpx

from payment_canary.checks.base import CheckFailure

API_BASE = "https://api.mercadopago.com"
_V1 = re.compile(r"v1=[0-9a-fA-F]{16,}")


def open_mp_client(timeout: float) -> httpx.Client:
    return httpx.Client(
        base_url=API_BASE,
        timeout=timeout,
        follow_redirects=False,
    )


def public_mp_error(exc: BaseException, *secrets: str) -> str:
    message = " ".join(str(exc).split())
    return redact(message, *secrets)[:300]


def redact(message: str, *secrets: str) -> str:
    redacted = message
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[redacted]")
    return _V1.sub("v1=[redacted]", redacted)


def require_json_object(response: httpx.Response, *, what: str, secrets: tuple[str, ...]) -> dict:
    if response.status_code < 200 or response.status_code >= 300:
        raise CheckFailure(
            f"Mercado Pago {what} returned HTTP {response.status_code}: "
            + redact(_body_snippet(response), *secrets)
        )
    try:
        body = response.json()
    except ValueError as exc:
        raise CheckFailure(f"Mercado Pago {what} did not return JSON.") from exc
    if not isinstance(body, dict):
        raise CheckFailure(f"Mercado Pago {what} JSON must be an object.")
    return body


def _body_snippet(response: httpx.Response) -> str:
    message = ""
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        raw = body.get("message")
        if isinstance(raw, str):
            message = raw
    if not message:
        message = response.text
    return " ".join(message.split())[:180]
