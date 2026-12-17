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
| `applied` | yes | Integer. Times the handler applied the payment's business effect for `ref` (fulfillment, capture, or the equivalent). It is not a count of status transitions. Applying that effect again for a payment that is already `succeeded` increments `applied` even though `status` stays `succeeded`. An idempotent handler that skips the duplicate does not increment it. `deliveries` still increases. `payment_intent.created` then `payment_intent.succeeded` is 2 when both effects ran. |
| `updated_at` | yes | Non-empty ISO-8601 string. The canary does not compare it. A missing `updated_at` is `unverified`. |

A non-2xx response fails the check with `STATE_URL returned HTTP <code>.` The body is not logged. A body that is not JSON, or not a JSON object, fails the same way. A missing field, a boolean, or a non-integer `deliveries` or `applied` is `unverified` with a short message. It does not raise. A v1 body (`count` and `event_ids` only) is `unverified`.

## Replay verdicts

`mp.replay`, and `stripe.replay` when the replay URL is not `WEBHOOK_URL`, use the same rules. Both read `STATE_URL` immediately before the two webhook POSTs and again after both POSTs are 2xx. The lab demo sets `REPLAY_WEBHOOK_URL` to the local receiver, so Stripe replay uses this path.

When `STATE_URL` is set and the Stripe replay URL is `WEBHOOK_URL`, `stripe.replay` does not use the delta. It polls until `deliveries` is at least 1 and `applied` is at least 1, which is Stripe's own delivery, POSTs the event once, and fails unless `applied` is then exactly 1. `applied` 2 is a failure. A missing delivery on timeout fails the check and sends no POST. That path is unit-tested with mocks. In Stripe test mode against the disposable example app (`examples/stripe-app`), not CI, replay was ok at `applied` 1; with `DEDUP_DISABLED=1` replay failed at `applied` 2. That is not what `self-test` exercises; `self-test` signs events locally and POSTs to `REPLAY_WEBHOOK_URL` without calling Stripe ([README](../README.md#try-without-stripe-self-test)).

On the two-post path, the verdict uses the difference. A 404 on the before read counts as deliveries 0 and applied 0. A 404 on the after read fails the check. A baseline read that errors (any status other than 404, or a timeout) fails the check and the two POSTs are not sent. Replaying an event the app already applied is ok: the two posts add deliveries and applied does not change. A read that returns a v1 body, before or after the posts, is `unverified`.

| Verdict | When |
| --- | --- |
| `ok` | Δdeliveries >= 2, Δapplied <= 1, and applied after the replay is at least 1 |
| `fail` | Δapplied >= 2 (duplicate processing), a counter decreased (`after` < `before`), applied is still 0 after the two deliveries (lost event), or the baseline read errored |
| `unverified` | Δdeliveries < 2, unless Δapplied >= 2, which is `fail`. Also a before or after body that is unreadable or v1 |
| `unverified` (no GET) | `STATE_URL` is unset. The two POSTs were still 2xx. |

Two applications during the replay fail the check as duplicate processing. Applied still 0 after the deliveries fails as a lost event: the app acknowledged the webhook and did not apply the payment. Each application increments `applied`, including when `status` stays `succeeded`. This does not detect an app that re-applies an old event exactly once. That replay increases applied by 1, which is also what a first apply looks like, so the check stays ok.

Mercado Pago replay verdicts are unit-tested with mocks. On 2026-12-14, locally, against a real app with Mercado Pago sandbox, `mp roundtrip`, `mp replay`, and `mp reconcile` were ok, and replay failed when the app applied the same payment twice. The webhook was delivered by the canary's signed POST, not by Mercado Pago. Applied was counted in the app's canary recorder, not fulfillment (unverified). The lab receiver speaks Stripe.

`stripe.out_of_order` is skipped when `STATE_URL` is unset and sends nothing. When it is set, the check reads this v2 object once, after the posts, and is ok only when `status` equals `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). It does not compare `deliveries` or `applied`. A body it cannot parse is `unverified`.

`mp.reconcile` is skipped when `STATE_URL` is unset. Otherwise each payment from the last 24 hours must have `applied >= 1` and `status` equal to that payment's Mercado Pago status (`approved` for a canary payment). `applied` 0 fails as missing.

## Local reference receiver

`examples/receiver/app.py` is a reference implementation of this contract. It is not for production. The store is process memory, a restart forgets every payment, and the only access check is an optional bearer token. Do not deploy it.

The demo workflow in this repository starts that process on `127.0.0.1:8765` and sends replay and out-of-order there. A real application uses its own webhook endpoint and its own `STATE_URL`. The round trip still uses the public `WEBHOOK_URL`, because Stripe has to reach that host.

`POST /stripe/webhook` checks `Stripe-Signature` with `STRIPE_WEBHOOK_SECRET`. `GET /state` is the canary's `STATE_URL`. `GET /health` is only for startup.

Status follows event order, not arrival order. The key is `(created, type rank)`. `payment_intent.succeeded` ranks above `payment_intent.created` when `created` is equal. An older event that arrives after a newer one does not change `status` and does not apply the effect again. With dedup on, a newer event whose status is already stored does not apply the effect again: the handler is idempotent, so `applied` stays. `deliveries` increments on every accepted POST. Set `RECEIVER_DEDUP=0` to apply the effect on every delivery, including a second `succeeded` that leaves `status` unchanged. That second application increments `applied`. That is a lab switch for a buggy app, not a production mode. The default is `1`.

```bash
uv run uvicorn --app-dir examples receiver.app:app --host 127.0.0.1 --port 8765
```

## Reference endpoint

The sketch below is the same idea with a database. The file above is the one this repository runs. Record each webhook event id once, keep the payment's latest status, and answer the GET above.

```python
"""Sketch only. Not imported by payment-canary."""

import hmac
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import ProcessedEvent, PaymentRecord, get_session

app = FastAPI()
STATE_TOKEN = "replace-with-the-same-secret-as-STATE_TOKEN"


def require_token(authorization: str | None = Header(default=None)) -> None:
    expected = f"Bearer {STATE_TOKEN}".encode()
    supplied = (authorization or "").encode()
    if not hmac.compare_digest(supplied, expected):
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
            status="",
            deliveries=0,
            applied=0,
            updated_at=now,
        )
        session.add(payment)
    payment.deliveries += 1
    already = session.scalar(select(ProcessedEvent).where(ProcessedEvent.event_id == event_id))
    if already is not None:
        session.commit()
        return
    session.add(ProcessedEvent(event_id=event_id, provider=provider, ref=ref))
    if apply_payment_effect(payment, status):
        payment.applied += 1
        payment.updated_at = now
    payment.status = status
    session.commit()


def apply_payment_effect(payment: PaymentRecord, status: str) -> bool:
    """Run the business effect. Return True when it ran.

    Return True when this call fulfills a payment that is already
    `succeeded`. The caller then increments `applied` and `status` stays
    `succeeded`. Return False only when this call did not apply the effect.
    Comparing `status` with the stored value is not that fact. This sketch
    does not fulfill an outcome it already stored, so it returns False then.
    """
    if payment.status == status:
        return False
    return True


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

`applied` increases by 1 each time `apply_payment_effect` returns True. When a handler fulfills an already-succeeded payment, that call returns True, so `applied` increases while `status` stays `succeeded`. The function above returns False in that case only because this sketch does not fulfill again. Two different effects, such as created and then succeeded, make `applied` 2 when both ran. A repeated event id returns before that call, so it does not increment `applied`. Replay compares the before and after reads, not the cumulative totals. Replaying an event that was already applied is ok. Two applications during the replay fail the check.

## Migrating from v1

v1 returned `count` (distinct event ids) and `event_ids`. Both fields are removed. A handler that dedups by event id and reports only `count` cannot show a double apply: the duplicate never increases `count`, so a replay looked successful even when the app applied it twice. v2 counts every delivery in `deliveries` and counts business-effect applications in `applied`. A second application of an already-succeeded payment increments `applied` even when `status` does not change. Replay is ok when the two posts increase deliveries by at least 2, applied grows by at most 1, and applied afterwards is at least 1. A v1 body, on the before read or the after read, is `unverified`, not `ok`. The before read then sends no POST.

Stripe `ref` is the PaymentIntent id on the event. Mercado Pago `ref` is `external_reference` on the payment, which the notification does not carry; the receiver loads the payment and stores that reference.
