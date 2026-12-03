"""Shared Stripe client settings.

Reads are idempotent. PaymentIntent create and confirm already send idempotency
keys, so the client may retry them. `max_network_retries` is 2 for every client.
"""

from typing import Any

import stripe

MAX_NETWORK_RETRIES = 2


def open_stripe_client(api_key: str, timeout_seconds: float) -> tuple[stripe.StripeClient, Any]:
    http_client = stripe.HTTPXClient(timeout=timeout_seconds, allow_sync_methods=True)
    client = stripe.StripeClient(
        api_key,
        http_client=http_client,
        max_network_retries=MAX_NETWORK_RETRIES,
    )
    return client, http_client


def public_stripe_error(exc: BaseException, api_key: str) -> str:
    message = " ".join(str(exc).split())
    if api_key:
        message = message.replace(api_key, "[redacted]")
    return message[:500]
