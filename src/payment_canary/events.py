"""JSON payloads for Stripe events the canary signs and delivers."""

import json
from typing import Any

from payment_canary.checks.base import CheckFailure


def dump_event(event: Any) -> str:
    """Serialize an event to the exact JSON string that will be signed and sent."""
    if hasattr(event, "to_dict"):
        data = event.to_dict(for_json=True)
    elif isinstance(event, dict):
        data = event
    else:
        raise CheckFailure("Event payload is not a JSON object.")
    if not isinstance(data, dict):
        raise CheckFailure("Event payload is not a JSON object.")
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def payment_intent_id_from_payload(payload: str) -> str:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise CheckFailure("Event payload is not JSON.") from exc
    obj = data.get("data", {}).get("object", {}) if isinstance(data, dict) else {}
    value = obj.get("id") if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value:
        raise CheckFailure("Event payload has no object id to use as the state ref.")
    return value


def payload_is_livemode(payload: str) -> bool:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return False
    return isinstance(data, dict) and data.get("livemode") is True


def build_payment_intent_event(
    *,
    event_id: str,
    event_type: str,
    payment_intent_id: str,
    status: str,
    created: int,
) -> str:
    """Build a minimal snapshot event for one PaymentIntent."""
    return dump_event(
        {
            "id": event_id,
            "object": "event",
            "type": event_type,
            "created": created,
            "livemode": False,
            "pending_webhooks": 0,
            "api_version": "2026-11-18.endive",
            "request": {"id": None, "idempotency_key": None},
            "data": {
                "object": {
                    "id": payment_intent_id,
                    "object": "payment_intent",
                    "status": status,
                }
            },
        }
    )
