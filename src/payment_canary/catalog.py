"""Artifacts shared by checks in one `run`.

The Stripe round trip records the PaymentIntent and the succeeded event. Replay
and out-of-order read that record instead of creating another payment. The
Mercado Pago round trip records the payment id and external_reference the same way.
"""

from dataclasses import dataclass


@dataclass
class RunCatalog:
    roundtrip_attempted: bool = False
    payment_intent_id: str | None = None
    event_id: str | None = None
    event_payload: str | None = None
    mp_roundtrip_attempted: bool = False
    mp_payment_id: str | None = None
    mp_external_reference: str | None = None
