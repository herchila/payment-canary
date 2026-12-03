"""STATE_URL contract.

Stripe:

`GET {STATE_URL}?provider=stripe&ref={payment_intent_id}`

Mercado Pago:

`GET {STATE_URL}?provider=mercadopago&ref={external_reference}`

For Mercado Pago, `ref` is the payment's `external_reference`. The webhook
notification's `data.id` is the Mercado Pago payment id, which is a different
value. The response is JSON:

```json
{"status": "succeeded", "count": 1}
```

- `status` (string): latest state the receiver stored for `ref`.
- `count` (integer): how many times that ref was recorded. A replayed event
  that the receiver handled idempotently has `count` 1.

The URL must be http or https and should not already carry a query string.
`provider` and `ref` are added by the canary. Non-2xx responses and JSON that
does not match this shape fail the check. The body is not logged.
"""

from dataclasses import dataclass

import httpx

from payment_canary.checks.base import CheckFailure


@dataclass(frozen=True)
class PaymentState:
    status: str
    count: int


def fetch_payment_state(
    client: httpx.Client,
    state_url: str,
    *,
    provider: str,
    ref: str,
) -> PaymentState:
    try:
        response = client.get(
            state_url,
            params={"provider": provider, "ref": ref},
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise CheckFailure(f"STATE_URL request failed: {type(exc).__name__}.") from exc
    if response.status_code < 200 or response.status_code >= 300:
        raise CheckFailure(f"STATE_URL returned HTTP {response.status_code}.")
    try:
        body = response.json()
    except ValueError as exc:
        raise CheckFailure("STATE_URL did not return JSON.") from exc
    if not isinstance(body, dict):
        raise CheckFailure("STATE_URL JSON must be an object with status and count.")
    status = body.get("status")
    count = body.get("count")
    if not isinstance(status, str) or not status:
        raise CheckFailure("STATE_URL JSON must include a non-empty string status.")
    if isinstance(count, bool) or not isinstance(count, int):
        raise CheckFailure("STATE_URL JSON must include an integer count.")
    return PaymentState(status=status, count=count)
