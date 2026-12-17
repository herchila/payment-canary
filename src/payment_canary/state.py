"""STATE_URL contract v2.

See `docs/state-endpoint.md`. The canary sends `GET` with `provider` and `ref`.
Stripe uses the PaymentIntent id. Mercado Pago uses `external_reference`.
When `STATE_TOKEN` is set, the request includes `Authorization: Bearer <token>`.
The token is not logged.

A 2xx JSON object must include `status` (non-empty string), `deliveries` and
`applied` (integers; booleans are not integers), and `updated_at` (non-empty
string). `applied` counts business-effect applications, not status transitions.
A second fulfillment of an already-succeeded payment increments it. `count` and
`event_ids` are not read. HTTP errors and bodies that are not JSON objects fail
the check. A missing or non-integer field is unverified.

Replay reads this object immediately before its two posts and again after them.
A 404 on the before read is deliveries 0 and applied 0. The verdict uses the
difference. Replaying an event the app already applied increases deliveries and
leaves applied unchanged, and that is ok. Applying that effect twice during
the replay fails as duplicate processing, including when `status` stays
`succeeded`. Applied still 0 after the deliveries is a lost event: the app
acknowledged the webhook and did not apply the payment.
"""

from dataclasses import dataclass

import httpx

from payment_canary.checks.base import CheckFailure, CheckUnverified


@dataclass(frozen=True)
class PaymentState:
    status: str
    deliveries: int
    applied: int
    updated_at: str


def fetch_payment_state(
    client: httpx.Client,
    state_url: str,
    *,
    provider: str,
    ref: str,
    token: str = "",
    missing_is_zero: bool = False,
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
    if response.status_code == 404 and missing_is_zero:
        return PaymentState(status="", deliveries=0, applied=0, updated_at="")
    if response.status_code < 200 or response.status_code >= 300:
        raise CheckFailure(f"STATE_URL returned HTTP {response.status_code}.")
    try:
        body = response.json()
    except ValueError as exc:
        raise CheckFailure("STATE_URL did not return JSON.") from exc
    if not isinstance(body, dict):
        raise CheckFailure("STATE_URL JSON must be an object.")
    return _parse_state(body)


def lost_event_detail() -> str:
    """A 2xx delivery was recorded and the payment was not applied."""
    return "Lost event: the app acknowledged the webhook without applying the payment (applied=0)."


def duplicate_processing_detail(applied: int) -> str:
    """The payment effect was applied more than once."""
    return f"Duplicate processing: the payment was applied multiple times (applied={applied})."


def require_idempotent_replay(before: PaymentState, after: PaymentState) -> None:
    """Ok when the two posts arrived, applied grew by at most 1, and applied is not 0."""
    deliveries = after.deliveries - before.deliveries
    applied = after.applied - before.applied
    if deliveries < 0 or applied < 0:
        raise CheckFailure(
            "STATE_URL counters decreased during the replay "
            f"(deliveries {deliveries}, applied {applied})."
        )
    if applied >= 2:
        raise CheckFailure(
            f"STATE_URL applied increased by {applied} during the replay. "
            + duplicate_processing_detail(applied)
        )
    if deliveries < 2:
        raise CheckUnverified(
            f"STATE_URL deliveries increased by {deliveries} during the replay; "
            "the replay never reached the app."
        )
    if after.applied < 1:
        raise CheckFailure("STATE_URL applied is 0 after the replay. " + lost_event_detail())


def _parse_state(body: dict) -> PaymentState:
    status = body.get("status")
    deliveries = body.get("deliveries")
    applied = body.get("applied")
    updated_at = body.get("updated_at")
    invalid: list[str] = []
    if not isinstance(status, str) or not status:
        invalid.append("status")
    if isinstance(deliveries, bool) or not isinstance(deliveries, int):
        invalid.append("deliveries")
    if isinstance(applied, bool) or not isinstance(applied, int):
        invalid.append("applied")
    if not isinstance(updated_at, str) or not updated_at:
        invalid.append("updated_at")
    if invalid:
        names = ", ".join(invalid)
        raise CheckUnverified(f"STATE_URL JSON has a missing or non-integer field: {names}.")
    return PaymentState(
        status=status,
        deliveries=deliveries,
        applied=applied,
        updated_at=updated_at,
    )


def _public_state_error(exc: BaseException, token: str) -> str:
    message = f"STATE_URL request failed: {type(exc).__name__}."
    if token and token in message:
        message = message.replace(token, "[redacted]")
    return message
