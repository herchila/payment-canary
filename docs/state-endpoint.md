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

HTTP 2xx and a JSON object. Contract v2:

```json
{
  "status": "succeeded",
  "deliveries": 2,
  "applied": 1,
  "updated_at": "2026-12-03T18:00:00Z"
}
```

| Field | Required | Meaning |
| --- | --- | --- |
| `status` | yes | Non-empty string. Latest state stored for `ref`. |
| `deliveries` | yes | Integer. Webhook deliveries received for `ref`, including duplicates. A boolean is not an integer. |
| `applied` | yes | Integer. Times the handler applied a state change for `ref`. A duplicate that dedup drops does not increment it. |
| `updated_at` | yes | Non-empty ISO-8601 string. The canary does not compare it. |

A non-2xx response fails the check with `STATE_URL returned HTTP <code>.` The body is not logged. A body that is not JSON, or not a JSON object, fails the same way. A missing field, a boolean, or a non-integer `deliveries` or `applied` is `unverified` with a short message. It does not raise.

## Replay verdicts

`stripe.replay` and `mp.replay` use the same rules. Both webhook POSTs must be 2xx before the GET.

| Verdict | When |
| --- | --- |
| `ok` | `deliveries >= 2` and `applied == 1` |
| `fail` | `applied >= 2`, or `deliveries >= 2` and `applied` is not 1 |
| `unverified` | `deliveries < 2` (the replay never reached the app), or a required field is missing or not an integer |
| `unverified` (no GET) | `STATE_URL` is unset. The two POSTs were still 2xx. |

`stripe.out_of_order` is skipped when `STATE_URL` is unset and sends nothing. When it is set, the check reads this v2 object and is ok only when `status` equals `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). It does not compare `deliveries` or `applied`.

`mp.reconcile` is skipped when `STATE_URL` is unset. Otherwise each payment from the last 24 hours must have `applied >= 1` and `status` equal to that payment's Mercado Pago status (`approved` for a canary payment). `applied` 0 fails as missing.

## Local reference receiver

`examples/receiver/app.py` is a reference implementation of this contract. It is not for production. The store is process memory, a restart forgets every payment, and the only access check is an optional bearer token. Do not deploy it.

The demo workflow in this repository starts that process on `127.0.0.1:8765` and sends replay and out-of-order there. A real application uses its own webhook endpoint and its own `STATE_URL`. The round trip still uses the public `WEBHOOK_URL`, because Stripe has to reach that host.

`POST /stripe/webhook` checks `Stripe-Signature` with `STRIPE_WEBHOOK_SECRET`. `GET /state` is the canary's `STATE_URL`. `GET /health` is only for startup.

Status follows event order, not arrival order. The key is `(created, type rank)`. `payment_intent.succeeded` ranks above `payment_intent.created` when `created` is equal. An older event that arrives after a newer one does not change `status` and does not increment `applied`. `deliveries` increments on every accepted POST. Set `RECEIVER_DEDUP=0` to apply every delivery. That is a lab switch for a buggy app, not a production mode. The default is `1`.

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
    payment = session.scalar(
        select(PaymentRecord).where(
            PaymentRecord.provider == provider,
            PaymentRecord.ref == ref,
        )
    )
    now = datetime.now(timezone.utc)
    if payment is None:
        payment = PaymentRecord(
            provider=provider,
            ref=ref,
            status=status,
            deliveries=0,
            applied=0,
            updated_at=now,
        )
        session.add(payment)
    payment.deliveries += 1
    already = session.scalar(select(ProcessedEvent).where(ProcessedEvent.event_id == event_id))
    if already is None:
        session.add(ProcessedEvent(event_id=event_id, provider=provider, ref=ref))
        payment.applied += 1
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
    return {
        "status": payment.status,
        "deliveries": payment.deliveries,
        "applied": payment.applied,
        "updated_at": payment.updated_at.isoformat().replace("+00:00", "Z"),
    }
```

`applied` stays 1 when the same event id is delivered twice. It becomes 2 or more only if the handler applies the event again. That is the failure `stripe.replay` and `mp.replay` look for. `deliveries` is 2 after a replay even when `applied` is 1.

## Migrating from v1

v1 returned `count` (distinct event ids) and `event_ids`. Both fields are removed. A handler that dedups by event id and reports only `count` cannot show a double apply: the duplicate never increases `count`, so a replay looked successful even when the app applied it twice. v2 counts every delivery in `deliveries` and counts handler applications in `applied`. Replay is ok only when `deliveries >= 2` and `applied == 1`. A v1 body is `unverified`, not `ok`.

Stripe `ref` is the PaymentIntent id on the event. Mercado Pago `ref` is `external_reference` on the payment, which the notification does not carry; the receiver loads the payment and stores that reference.
