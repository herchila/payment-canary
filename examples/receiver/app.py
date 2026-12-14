"""In-memory Stripe receiver and STATE_URL (contract v2).

Reference implementation for the contract. Not for production: the store is
the process memory, there is no authentication beyond an optional bearer
token, and a restart forgets every payment. Do not deploy it.

The demo workflow in this repository starts it on 127.0.0.1:8765. A real app
uses its own webhook endpoint and its own STATE_URL. Stripe's own delivery
still goes to WEBHOOK_URL. Replay and out-of-order POST here, then GET /state.

    uv run uvicorn --app-dir examples receiver.app:app --host 127.0.0.1 --port 8765

Environment:
- STRIPE_WEBHOOK_SECRET: verifies Stripe-Signature. Required for POSTs.
- STATE_TOKEN: if set, GET /state requires Authorization: Bearer <token>.
- RECEIVER_DEDUP: 1 (default) ignores a repeated event id. 0 applies the
  business effect on every delivery, including a second `succeeded` that
  leaves `status` unchanged. That is the lab switch for a buggy app.

`deliveries` counts every accepted POST for that ref, including duplicates.
`applied` counts business-effect applications, not status transitions. A
second fulfillment of an already-`succeeded` payment increments it. With
dedup on, a repeated event id does not apply the effect again, and a newer
event whose status is already stored does not either.

Status follows event order, not arrival order. The key is `(created, type rank)`.
`payment_intent.succeeded` ranks above `payment_intent.created` when `created`
is equal. An older event that arrives after a newer one does not change `status`
and does not apply the effect again.
"""

import hmac
import json
import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime

import stripe
from fastapi import FastAPI, HTTPException, Request

_TYPE_RANK = {
    "payment_intent.created": 1,
    "payment_intent.succeeded": 2,
}


def business_effect_applied(
    *,
    dedup: bool,
    stored_status: str,
    status: str,
    stored_order: tuple[int, int],
    order: tuple[int, int],
) -> bool:
    """Whether this delivery applied the payment's business effect.

    `applied` counts these applications. It is not a count of status
    transitions. Dedup off applies the effect on every delivery, including a
    second `succeeded` that leaves `status` unchanged. Dedup on does not
    apply it for a stale event or for a newer event whose status is already
    stored. The caller skips a repeated event id before this runs.
    """
    if not dedup:
        return True
    if order < stored_order:
        return False
    return stored_status != status


@dataclass
class PaymentRecord:
    status: str
    order: tuple[int, int]
    deliveries: int = 0
    applied: int = 0
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class MemoryStore:
    """Process-local store. A restart forgets every payment."""

    def __init__(self, *, dedup: bool = True) -> None:
        self._dedup = dedup
        self._lock = threading.Lock()
        self._seen: set[str] = set()
        self._payments: dict[tuple[str, str], PaymentRecord] = {}

    def record(
        self,
        *,
        provider: str,
        ref: str,
        event_id: str,
        event_type: str,
        created: int,
        status: str,
    ) -> PaymentRecord:
        order = (created, _TYPE_RANK.get(event_type, 0))
        with self._lock:
            now = datetime.now(UTC)
            key = (provider, ref)
            current = self._payments.get(key)
            if current is None:
                current = PaymentRecord(status="", order=(-1, -1), updated_at=now)
                self._payments[key] = current
            current.deliveries += 1
            if self._dedup and event_id in self._seen:
                return current
            self._seen.add(event_id)
            if business_effect_applied(
                dedup=self._dedup,
                stored_status=current.status,
                status=status,
                stored_order=current.order,
                order=order,
            ):
                current.applied += 1
                current.updated_at = now
            if order >= current.order:
                current.status = status
                current.order = order
            return current

    def get(self, provider: str, ref: str) -> PaymentRecord | None:
        with self._lock:
            return self._payments.get((provider, ref))


def create_app(*, webhook_secret: str, state_token: str = "", dedup: bool = True) -> FastAPI:
    """Build the app. Tests pass the secret in; uvicorn uses create_app_from_env."""
    store = MemoryStore(dedup=dedup)
    app = FastAPI(title="payment-canary reference receiver")

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/stripe/webhook")
    async def stripe_webhook(request: Request) -> dict[str, bool]:
        if not webhook_secret:
            raise HTTPException(status_code=500, detail="STRIPE_WEBHOOK_SECRET is not configured.")
        payload = await request.body()
        signature = request.headers.get("stripe-signature", "")
        try:
            stripe.WebhookSignature.verify_header(
                payload,
                signature,
                webhook_secret,
                tolerance=300,
            )
        except stripe.SignatureVerificationError as exc:
            raise HTTPException(status_code=400, detail="Stripe signature rejected.") from exc
        try:
            event = json.loads(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Webhook body is not JSON.") from exc
        if not isinstance(event, dict):
            raise HTTPException(status_code=400, detail="Webhook body is not a JSON object.")
        if event.get("livemode") is True:
            raise HTTPException(status_code=400, detail="Livemode events are not stored.")
        event_id = event.get("id")
        event_type = event.get("type")
        created = event.get("created")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        obj = data.get("object") if isinstance(data.get("object"), dict) else {}
        ref = obj.get("id")
        status = obj.get("status")
        if not isinstance(event_id, str) or not event_id:
            raise HTTPException(status_code=400, detail="Event id is missing.")
        created_ok = isinstance(created, int) and not isinstance(created, bool)
        if not isinstance(event_type, str) or not created_ok:
            raise HTTPException(status_code=400, detail="Event type or created time is missing.")
        if not isinstance(ref, str) or not ref or not isinstance(status, str) or not status:
            raise HTTPException(status_code=400, detail="Payment id or status is missing.")
        store.record(
            provider="stripe",
            ref=ref,
            event_id=event_id,
            event_type=event_type,
            created=created,
            status=status,
        )
        return {"ok": True}

    @app.get("/state")
    def state(provider: str, ref: str, request: Request) -> dict[str, object]:
        if state_token:
            authorization = request.headers.get("authorization", "")
            expected = f"Bearer {state_token}".encode()
            if not hmac.compare_digest(authorization.encode(), expected):
                raise HTTPException(status_code=401, detail="Unauthorized.")
        record = store.get(provider, ref)
        if record is None:
            raise HTTPException(status_code=404, detail="No state for this ref.")
        return {
            "status": record.status,
            "deliveries": record.deliveries,
            "applied": record.applied,
            "updated_at": record.updated_at.isoformat().replace("+00:00", "Z"),
        }

    return app


def _dedup_from_env() -> bool:
    return os.environ.get("RECEIVER_DEDUP", "1").strip() != "0"


def create_app_from_env() -> FastAPI:
    return create_app(
        webhook_secret=os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip(),
        state_token=os.environ.get("STATE_TOKEN", "").strip(),
        dedup=_dedup_from_env(),
    )


app = create_app_from_env()
