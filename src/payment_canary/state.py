"""STATE_URL contract.

See `docs/state-endpoint.md` for the full contract and a copyable endpoint.

The canary sends `GET` with `provider` and `ref`. Stripe uses the PaymentIntent
id. Mercado Pago uses `external_reference`. When `STATE_TOKEN` is set, the
request includes `Authorization: Bearer <token>`. The token is not logged.

The checks require JSON `status` (string) and `count` (integer). Extra fields
such as `event_ids` and `updated_at` are allowed and ignored.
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
    token: str = "",
) -> PaymentState:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = client.get(
            state_url,
            params={"provider": provider, "ref": ref},
            headers=headers,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise CheckFailure(_public_state_error(exc, token)) from exc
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


def _public_state_error(exc: BaseException, token: str) -> str:
    message = f"STATE_URL request failed: {type(exc).__name__}."
    if token and token in message:
        message = message.replace(token, "[redacted]")
    return message
