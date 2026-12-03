"""Artifacts shared by checks in one `run`.

The round trip records the PaymentIntent and the succeeded event. Replay and
out-of-order read that record instead of creating another payment.
"""

from dataclasses import dataclass


@dataclass
class RunCatalog:
    roundtrip_attempted: bool = False
    payment_intent_id: str | None = None
    event_id: str | None = None
    event_payload: str | None = None
