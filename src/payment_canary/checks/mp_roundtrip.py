"""Create one approved Mercado Pago test payment.

The cardholder name `APRO` and the card number are Mercado Pago's published
test-card values for an approved result. The call is refused unless
`MP_ACCESS_TOKEN` starts with `TEST-`. An `X-Idempotency-Key` is sent on the
card-token and payment requests. `live_mode: true` fails the check.
"""

import uuid

import httpx

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.mp_http import open_mp_client, public_mp_error, require_json_object
from payment_canary.mp_keys import MpCredentialError, validate_mp_access_token

CHECK_NAME = "mp.roundtrip"

# Published Mercado Pago test card. Cardholder APRO approves the test payment.
_TEST_CARD_NUMBER = "4509953566233704"
_TEST_CARDHOLDER = "APRO"
_TEST_SECURITY_CODE = "123"
_TEST_EXPIRATION_MONTH = 11
_TEST_EXPIRATION_YEAR = 2030
_TEST_PAYMENT_METHOD = "visa"
_TEST_PAYER_EMAIL = "test_user_canary@testuser.com"


class MercadoPagoRoundtripCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        catalog: RunCatalog | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog if catalog is not None else RunCatalog()
        self._clock = clock or SystemClock()

    def run(self) -> CheckResult:
        started = self._clock.monotonic()
        try:
            detail = self._execute()
            ok = True
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, self._clock.monotonic() - started),
        )

    def _execute(self) -> str:
        self._catalog.mp_roundtrip_attempted = True
        try:
            token = validate_mp_access_token(
                self._settings.mp.access_token,
                creates_payment=True,
            )
        except MpCredentialError as exc:
            raise CheckFailure(str(exc)) from exc
        external_reference = f"payment-canary-{uuid.uuid4().hex}"
        timeout = self._settings.stripe.http_timeout_seconds
        secrets = (token, _TEST_CARD_NUMBER, _TEST_SECURITY_CODE)
        try:
            with open_mp_client(timeout) as client:
                card_token = self._card_token(client, token, secrets)
                payment = self._payment(
                    client,
                    token,
                    secrets,
                    card_token=card_token,
                    external_reference=external_reference,
                )
        except httpx.HTTPError as exc:
            raise CheckFailure(
                "Mercado Pago request failed: " + public_mp_error(exc, *secrets)
            ) from exc
        payment_id = payment.get("id")
        status = payment.get("status")
        live_mode = payment.get("live_mode")
        if not isinstance(payment_id, int | str) or str(payment_id).strip() == "":
            raise CheckFailure("Mercado Pago did not return a payment id.")
        payment_id_text = str(payment_id).strip()
        if live_mode is True:
            raise CheckFailure(
                f"Payment {payment_id_text} was created with live_mode true. "
                "Refusing to treat it as a test payment."
            )
        if status != "approved":
            detail = payment.get("status_detail")
            extra = f" ({detail})" if isinstance(detail, str) and detail else ""
            raise CheckFailure(
                f"Payment {payment_id_text} status is {status!s}{extra}; expected approved."
            )
        returned_ref = payment.get("external_reference")
        if returned_ref != external_reference:
            raise CheckFailure("Mercado Pago did not echo the external_reference.")
        self._catalog.mp_payment_id = payment_id_text
        self._catalog.mp_external_reference = external_reference
        return (
            f"Created payment {payment_id_text} with external_reference {external_reference}; "
            "status approved."
        )

    def _card_token(self, client: httpx.Client, token: str, secrets: tuple[str, ...]) -> str:
        response = client.post(
            "/v1/card_tokens",
            headers=_headers(token),
            json={
                "card_number": _TEST_CARD_NUMBER,
                "expiration_month": _TEST_EXPIRATION_MONTH,
                "expiration_year": _TEST_EXPIRATION_YEAR,
                "security_code": _TEST_SECURITY_CODE,
                "cardholder": {
                    "name": _TEST_CARDHOLDER,
                    "identification": {"type": "DNI", "number": "12345678"},
                },
            },
        )
        body = require_json_object(response, what="card token", secrets=secrets)
        card_token = body.get("id")
        invalid = (
            not isinstance(card_token, str)
            or not card_token
            or any(char.isspace() for char in card_token)
        )
        if invalid:
            raise CheckFailure("Mercado Pago did not return a card token id.")
        return card_token

    def _payment(
        self,
        client: httpx.Client,
        token: str,
        secrets: tuple[str, ...],
        *,
        card_token: str,
        external_reference: str,
    ) -> dict:
        response = client.post(
            "/v1/payments",
            headers=_headers(token),
            json={
                "transaction_amount": self._settings.stripe.amount,
                "token": card_token,
                "description": "payment-canary",
                "installments": 1,
                "payment_method_id": _TEST_PAYMENT_METHOD,
                "binary_mode": True,
                "external_reference": external_reference,
                "payer": {"email": _TEST_PAYER_EMAIL},
            },
        )
        return require_json_object(
            response,
            what="payment",
            secrets=(*secrets, card_token),
        )


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Idempotency-Key": uuid.uuid4().hex,
    }
