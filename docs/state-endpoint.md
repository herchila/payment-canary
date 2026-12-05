# STATE_URL contract

The canary asks the receiver one question after it delivers webhooks: what did you store for this payment? One GET serves Stripe and Mercado Pago. The canary does not send a `run_id`.

## Request

`GET {STATE_URL}?provider={provider}&ref={ref}`

| Item | Value |
| --- | --- |
| Method | `GET` |
| URL | `STATE_URL`. Must be `http` or `https` and should not already have a query string. Redirects are not followed. |
| Timeout | `PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS` (default 20 seconds, maximum 120) for the whole request. There is no retry. |
| `provider` | `stripe` or `mercadopago`. |
| `ref` | Stripe: the PaymentIntent id (`pi_...`). Mercado Pago: the payment `external_reference` (`payment-canary-<hex>`), not the Mercado Pago payment id. |
| Auth | When `STATE_TOKEN` is set, `Authorization: Bearer <STATE_TOKEN>`. When it is empty, that header is omitted. The token is never written to the report or the job log. |

## Response

HTTP 2xx and a JSON object. The canary requires these two fields and ignores anything else:

```json
{
  "status": "succeeded",
  "count": 1,
  "event_ids": ["evt_123"],
  "updated_at": "2026-12-03T18:00:00Z"
}
```

| Field | Required by the canary | Meaning |
| --- | --- | --- |
| `status` | yes | Non-empty string. Latest state stored for `ref`. |
| `count` | yes | Integer. Distinct event ids stored for `ref`. The same id posted again does not increase it. A boolean is not an integer. |
| `event_ids` | no | Distinct webhook event ids already processed for this payment. The reference server below returns them. The canary does not read them. |
| `updated_at` | no | ISO-8601 time of the last stored change. The canary does not read it. |

A non-2xx response fails the check with `STATE_URL returned HTTP <code>.` The body is not logged. A body that is not a JSON object, a missing `status`, or a `count` that is not an integer fails with a short message and no response body.

## How each check uses it

| Check | If `STATE_URL` is unset | If it is set |
| --- | --- | --- |
| `stripe.replay` | Both webhook POSTs must be 2xx. The result is `unverified`. | `count` must be exactly 1. `status` is reported and not compared. |
| `stripe.out_of_order` | Skipped. No events are sent. | `status` must equal `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). `count` is not compared. |
| `mp.replay` | Same as Stripe replay: `unverified` after two 2xx deliveries. | `count` must be exactly 1. `ref` is `external_reference`. |
| `mp.reconcile` | Skipped. Mercado Pago is not searched. | For each payment in the last 24 hours, `count` 0 is missing and fails. `status` must equal that payment's Mercado Pago status (`approved` for a canary payment). |

## Local reference receiver

`examples/receiver/app.py` is a reference implementation of this contract. It is not for production. The store is process memory, a restart forgets every payment, and the only access check is an optional bearer token. Do not deploy it.

The demo workflow in this repository starts that process on `127.0.0.1:8765` and sends replay and out-of-order there. A real application uses its own webhook endpoint and its own `STATE_URL`. The round trip still uses the public `WEBHOOK_URL`, because Stripe has to reach that host.

`POST /stripe/webhook` checks `Stripe-Signature` with `STRIPE_WEBHOOK_SECRET`. `GET /state` is the canary's `STATE_URL`. `GET /health` is only for startup.

Status follows event order, not arrival order. The key is `(created, type rank)`. `payment_intent.succeeded` ranks above `payment_intent.created` when `created` is equal. An older event that arrives after a newer one does not change `status`. `count` is `len(event_ids)`.

```bash
uv run uvicorn --app-dir examples receiver.app:app --host 127.0.0.1 --port 8765
```

## Reference endpoint

The sketch below is the same idea with a database. The file above is the one this repository runs. Record each webhook event id once, keep the payment's latest status, and answer the GET above.

```python
"""Sketch only. Not imported by payment-canary."""

from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import ProcessedEvent, PaymentRecord, get_session

app = FastAPI()
STATE_TOKEN = "replace-with-the-same-secret-as-STATE_TOKEN"


def require_token(authorization: str | None = Header(default=None)) -> None:
    if authorization != f"Bearer {STATE_TOKEN}":
        raise HTTPException(status_code=401)


def record_webhook(
    session: Session, *, provider: str, ref: str, event_id: str, status: str
) -> None:
    """Call this from the webhook handler, inside the same transaction."""
    already = session.scalar(select(ProcessedEvent).where(ProcessedEvent.event_id == event_id))
    if already is None:
        session.add(ProcessedEvent(event_id=event_id, provider=provider, ref=ref))
    payment = session.scalar(
        select(PaymentRecord).where(
            PaymentRecord.provider == provider,
            PaymentRecord.ref == ref,
        )
    )
    now = datetime.now(timezone.utc)
    if payment is None:
        session.add(PaymentRecord(provider=provider, ref=ref, status=status, updated_at=now))
    else:
        payment.status = status
        payment.updated_at = now
    session.commit()


@app.get("/payments/state")
def payment_state(
    provider: str,
    ref: str,
    session: Session = Depends(get_session),
    _: None = Depends(require_token),
) -> dict:
    payment = session.scalar(
        select(PaymentRecord).where(
            PaymentRecord.provider == provider,
            PaymentRecord.ref == ref,
        )
    )
    if payment is None:
        raise HTTPException(status_code=404)
    event_ids = session.scalars(
        select(ProcessedEvent.event_id).where(
            ProcessedEvent.provider == provider,
            ProcessedEvent.ref == ref,
        )
    ).all()
    return {
        "status": payment.status,
        "count": len(event_ids),
        "event_ids": list(event_ids),
        "updated_at": payment.updated_at.isoformat().replace("+00:00", "Z"),
    }
```

`count` is 1 when the payment has been recorded, including after the same event id is delivered twice. It becomes greater than 1 only if the receiver stores a second processing of the same payment instead of ignoring the duplicate. That is the failure `stripe.replay` and `mp.replay` look for.

Stripe `ref` is the PaymentIntent id on the event. Mercado Pago `ref` is `external_reference` on the payment, which the notification does not carry; the receiver loads the payment and stores that reference.
