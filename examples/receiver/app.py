"""In-memory Stripe receiver and STATE_URL.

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

count is the number of distinct event ids stored for that payment. Posting the
same id again does not increase it. A newer event (higher created time, with
payment_intent.succeeded ahead of payment_intent.created at the same time)
replaces the stored status. An older event that arrives late does not.
"""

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


@dataclass
class PaymentRecord:
    status: str
    order: tuple[int, int]
    event_ids: list[str] = field(default_factory=list)
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class MemoryStore:
    """Process-local store. A restart forgets every payment."""

    def __init__(self) -> None:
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
            if event_id in self._seen:
                current = self._payments.get((provider, ref))
                if current is None:
                    raise KeyError(ref)
                return current
            self._seen.add(event_id)
            key = (provider, ref)
            current = self._payments.get(key)
            now = datetime.now(UTC)
            if current is None:
                current = PaymentRecord(
                    status=status,
                    order=order,
                    event_ids=[event_id],
                    updated_at=now,
                )
                self._payments[key] = current
                return current
            current.event_ids.append(event_id)
            current.updated_at = now
            if order >= current.order:
                current.status = status
                current.order = order
            return current

    def get(self, provider: str, ref: str) -> PaymentRecord | None:
        with self._lock:
            return self._payments.get((provider, ref))


def create_app(*, webhook_secret: str, state_token: str = "") -> FastAPI:
    """Build the app. Tests pass the secret in; uvicorn uses create_app_from_env."""
    store = MemoryStore()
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
            if authorization != f"Bearer {state_token}":
                raise HTTPException(status_code=401, detail="Unauthorized.")
        record = store.get(provider, ref)
        if record is None:
            raise HTTPException(status_code=404, detail="No state for this ref.")
        return {
            "status": record.status,
            "count": len(record.event_ids),
            "event_ids": list(record.event_ids),
            "updated_at": record.updated_at.isoformat().replace("+00:00", "Z"),
        }

    return app


def create_app_from_env() -> FastAPI:
    return create_app(
        webhook_secret=os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip(),
        state_token=os.environ.get("STATE_TOKEN", "").strip(),
    )


app = create_app_from_env()
