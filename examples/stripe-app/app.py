"""Disposable Stripe app for a canary run. Not for production.

POST /payments creates one test PaymentIntent. POST /webhooks/stripe verifies
Stripe-Signature (whsec_) and applies the payment's business effect once.
GET /state is the canary snapshot. DEDUP_DISABLED=1 applies that effect on
every current delivery so a replay can show applied == 2. An older event, or
any event that would replace succeeded, does not change status or applied.
RACE_CHECK_THEN_INSERT=1 (default off) reads, waits for 3 copies, then increments applied.

    uv run uvicorn --app-dir examples/stripe-app app:app --host 127.0.0.1 --port 8080

The signing secret must be the Dashboard endpoint secret, the same value the
canary uses. `stripe listen` prints a different secret.
"""

import asyncio
import hmac
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import stripe
from fastapi import FastAPI, Header, HTTPException, Request

_RACE_PARTIES = 3
_RACE_WAIT_SECONDS = 2.0
_RACE_SLEEP_SECONDS = 0.05

_SCHEMA = """
CREATE TABLE IF NOT EXISTS payments (
    ref TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    deliveries INTEGER NOT NULL,
    applied INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    event_created INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    ref TEXT NOT NULL
);
"""


def create_app(
    *,
    db_path: str,
    webhook_secret: str,
    state_token: str,
    dedup_disabled: bool = False,
    race_check_then_insert: bool = False,
    api_key: str = "",
    payment_creator: Callable[[str], str] | None = None,
) -> FastAPI:
    """Build the app. Tests pass a database path; uvicorn uses create_app_from_env."""
    lock = threading.Lock()
    race_barrier = threading.Barrier(_RACE_PARTIES) if race_check_then_insert else None
    creator = payment_creator or _create_test_payment_intent
    app = FastAPI(title="payment-canary stripe example")

    @app.post("/payments")
    def create_payment() -> dict[str, str]:
        key = _test_key(api_key)
        return {"id": creator(key)}

    @app.post("/webhooks/stripe")
    async def stripe_webhook(request: Request) -> dict[str, bool]:
        if not webhook_secret.startswith("whsec_"):
            raise HTTPException(status_code=500, detail="STRIPE_WEBHOOK_SECRET is not set.")
        payload = await request.body()
        signature = request.headers.get("stripe-signature", "")
        try:
            event = stripe.Webhook.construct_event(payload, signature, webhook_secret)
        except (ValueError, stripe.SignatureVerificationError):
            raise HTTPException(status_code=400, detail="Stripe signature rejected.")
        body = event.to_dict() if hasattr(event, "to_dict") else event
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Event payload is not an object.")
        if body.get("livemode") is True:
            raise HTTPException(status_code=400, detail="Livemode events are not stored.")
        event_id = body.get("id")
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        obj = data.get("object") if isinstance(data.get("object"), dict) else {}
        ref = obj.get("id")
        status = obj.get("status")
        if not isinstance(event_id, str) or not event_id:
            raise HTTPException(status_code=400, detail="Event id is missing.")
        if not isinstance(ref, str) or not ref.startswith("pi_"):
            raise HTTPException(status_code=400, detail="PaymentIntent id is missing.")
        if not isinstance(status, str) or not status:
            raise HTTPException(status_code=400, detail="Payment status is missing.")
        created = body.get("created")
        if isinstance(created, bool) or not isinstance(created, int):
            raise HTTPException(status_code=400, detail="Event created timestamp is missing.")
        kw = {"event_id": event_id, "ref": ref, "status": status, "created": created}
        if race_barrier is None:
            _record(db_path, lock, dedup_disabled=dedup_disabled, **kw)
        else:
            await asyncio.to_thread(_record_racy, db_path, lock, race_barrier, **kw)
        return {"ok": True}

    @app.get("/state")
    def state(
        provider: str,
        ref: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        if not _authorized(authorization, state_token):
            raise HTTPException(status_code=401, detail="Unauthorized.")
        if provider != "stripe":
            raise HTTPException(status_code=404, detail="No state for this ref.")
        row = _payment(db_path, lock, ref)
        if row is None:
            raise HTTPException(status_code=404, detail="No state for this ref.")
        return {
            "status": row["status"],
            "deliveries": row["deliveries"],
            "applied": row["applied"],
            "updated_at": row["updated_at"],
        }

    return app


def create_app_from_env() -> FastAPI:
    return create_app(
        db_path=os.environ.get("STRIPE_APP_DB", "stripe-app.sqlite3"),
        webhook_secret=os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip(),
        state_token=os.environ.get("STATE_TOKEN", "").strip(),
        dedup_disabled=_enabled(os.environ.get("DEDUP_DISABLED", "")),
        race_check_then_insert=_enabled(os.environ.get("RACE_CHECK_THEN_INSERT", "")),
        api_key=os.environ.get("STRIPE_API_KEY", ""),
    )


def _enabled(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _test_key(api_key: str) -> str:
    key = api_key.strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    if not key:
        raise HTTPException(status_code=400, detail="STRIPE_API_KEY is empty.")
    if key.startswith(("sk_live_", "rk_live_")):
        prefix = "sk_live_" if key.startswith("sk_live_") else "rk_live_"
        raise HTTPException(status_code=400, detail=f"STRIPE_API_KEY rejected (prefix {prefix}).")
    if not key.startswith(("sk_test_", "rk_test_")):
        raise HTTPException(
            status_code=400,
            detail="STRIPE_API_KEY must be a test key (sk_test_ or rk_test_).",
        )
    return key


def _create_test_payment_intent(api_key: str) -> str:
    client = stripe.StripeClient(api_key)
    try:
        intent = client.v1.payment_intents.create(
            {
                "amount": 50,
                "currency": "usd",
                "payment_method": "pm_card_visa",
                "confirm": True,
                "automatic_payment_methods": {"enabled": True, "allow_redirects": "never"},
            }
        )
    except stripe.StripeError:
        raise HTTPException(status_code=502, detail="Stripe rejected the test PaymentIntent.")
    if getattr(intent, "livemode", None) is True:
        raise HTTPException(status_code=400, detail="PaymentIntent is livemode.")
    payment_id = getattr(intent, "id", None)
    if not isinstance(payment_id, str) or not payment_id.startswith("pi_"):
        raise HTTPException(status_code=502, detail="Stripe did not return a PaymentIntent id.")
    return payment_id


def _connect(db_path: str) -> sqlite3.Connection:
    parent = Path(db_path).parent
    if parent != Path(""):
        parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(payments)")}
    if "event_created" not in columns:
        conn.execute("ALTER TABLE payments ADD COLUMN event_created INTEGER NOT NULL DEFAULT 0")
    return conn


def _record(
    db_path: str,
    lock: threading.Lock,
    *,
    event_id: str,
    ref: str,
    status: str,
    created: int,
    dedup_disabled: bool,
) -> None:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    with lock:
        conn = _connect(db_path)
        try:
            row = conn.execute(
                "SELECT status, applied, event_created FROM payments WHERE ref = ?",
                (ref,),
            ).fetchone()
            stored = "" if row is None else str(row["status"])
            applied = 0 if row is None else int(row["applied"])
            event_created = 0 if row is None else int(row["event_created"])
            seen = conn.execute(
                "SELECT 1 FROM events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            # Older than the stored event, or a step back from succeeded.
            stale = row is not None and (
                created < event_created or (stored == "succeeded" and status != "succeeded")
            )
            if not stale:
                same_effect = applied >= 1 and stored == status
                if dedup_disabled or (seen is None and not same_effect):
                    applied += 1
                    stored = status
                event_created = created
            if row is None:
                conn.execute(
                    "INSERT INTO payments "
                    "(ref, status, deliveries, applied, updated_at, event_created) "
                    "VALUES (?, ?, 1, ?, ?, ?)",
                    (ref, stored, applied, now, event_created),
                )
            else:
                conn.execute(
                    "UPDATE payments SET status = ?, deliveries = deliveries + 1, "
                    "applied = ?, updated_at = ?, event_created = ? WHERE ref = ?",
                    (stored, applied, now, event_created, ref),
                )
            if seen is None:
                conn.execute(
                    "INSERT INTO events (event_id, ref) VALUES (?, ?)",
                    (event_id, ref),
                )
            conn.commit()
        finally:
            conn.close()


def _record_racy(
    db_path: str,
    lock: threading.Lock,
    barrier: threading.Barrier,
    *,
    event_id: str,
    ref: str,
    status: str,
    created: int,
) -> None:
    """Read, wait until the other copies have read, then increment applied."""
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    with lock:
        conn = _connect(db_path)
        try:
            row = conn.execute(
                "SELECT status, applied FROM payments WHERE ref = ?", (ref,)
            ).fetchone()
            seen = conn.execute("SELECT 1 FROM events WHERE event_id = ?", (event_id,)).fetchone()
        finally:
            conn.close()
    already = seen is not None or (
        row is not None and int(row["applied"]) >= 1 and str(row["status"]) == status
    )
    try:
        barrier.wait(_RACE_WAIT_SECONDS)
    except threading.BrokenBarrierError:
        pass
    time.sleep(_RACE_SLEEP_SECONDS)
    with lock:
        conn = _connect(db_path)
        try:
            current = conn.execute("SELECT applied FROM payments WHERE ref = ?", (ref,)).fetchone()
            applied = (0 if current is None else int(current["applied"])) + (0 if already else 1)
            if current is None:
                conn.execute(
                    "INSERT INTO payments "
                    "(ref, status, deliveries, applied, updated_at, event_created) "
                    "VALUES (?, ?, 1, ?, ?, ?)",
                    (ref, status, applied, now, created),
                )
            else:
                conn.execute(
                    "UPDATE payments SET deliveries = deliveries + 1, applied = ?, updated_at = ?, "
                    "event_created = ? WHERE ref = ?",
                    (applied, now, created, ref),
                )
            conn.execute(
                "INSERT OR IGNORE INTO events (event_id, ref) VALUES (?, ?)", (event_id, ref)
            )
            conn.commit()
        finally:
            conn.close()


def _payment(db_path: str, lock: threading.Lock, ref: str) -> sqlite3.Row | None:
    with lock:
        conn = _connect(db_path)
        try:
            return conn.execute(
                "SELECT status, deliveries, applied, updated_at FROM payments WHERE ref = ?",
                (ref,),
            ).fetchone()
        finally:
            conn.close()


def _authorized(authorization: str | None, state_token: str) -> bool:
    if not state_token:
        return False
    supplied = (authorization or "").encode()
    expected = f"Bearer {state_token}".encode()
    return hmac.compare_digest(supplied, expected)


app = create_app_from_env()
