"""Create one approved Mercado Pago test order via `POST /v1/orders`.

`POST /v1/payments` returns 401 for Checkout Pro test tokens. The amount is the
account currency (ARS on the 2026-12-14 sandbox run). Cardholder `APRO`.
`TEST-` is legacy. `APP_USR-` requires `GET /users/me` tag `test_user` before
any POST. Card-token and order requests send `X-Idempotency-Key`.
`live_mode: true` fails unless that call confirmed `test_user`.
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
        timeout = self._settings.stripe.http_timeout_seconds
        try:
            with open_mp_client(timeout) as client:
                access = validate_mp_access_token(
                    self._settings.mp.access_token,
                    creates_payment=True,
                    client=client,
                )
        except MpCredentialError as exc:
            raise CheckFailure(str(exc)) from exc
        token = access.token
        external_reference = f"payment-canary-{uuid.uuid4().hex}"
        secrets = (token, _TEST_CARD_NUMBER, _TEST_SECURITY_CODE)
        try:
            with open_mp_client(timeout) as client:
                card_token = self._card_token(client, token, secrets)
                order = self._order(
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
        payment = _payment(order)
        payment_id = payment.get("id")
        if not isinstance(payment_id, int | str) or str(payment_id).strip() == "":
            raise CheckFailure("Mercado Pago did not return a payment id.")
        payment_id_text = str(payment_id).strip()
        live_mode = order.get("live_mode") is True or payment.get("live_mode") is True
        if live_mode and not access.confirmed_test_user:
            raise CheckFailure(
                f"Payment {payment_id_text} was created with live_mode true. "
                "Refusing to treat it as a test payment. "
                "The account was not confirmed as test_user."
            )
        if not _accredited(order) or not _accredited(payment):
            raise CheckFailure(
                f"Payment {payment_id_text} status is {payment.get('status')!s} "
                f"({payment.get('status_detail')!s}); expected processed (accredited)."
            )
        if order.get("external_reference") != external_reference:
            raise CheckFailure("Mercado Pago did not echo the external_reference.")
        self._catalog.mp_payment_id = payment_id_text
        self._catalog.mp_external_reference = external_reference
        return (
            f"Created payment {payment_id_text} with external_reference {external_reference}; "
            "status processed."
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

    def _order(
        self,
        client: httpx.Client,
        token: str,
        secrets: tuple[str, ...],
        *,
        card_token: str,
        external_reference: str,
    ) -> dict:
        amount = f"{self._settings.stripe.amount}.00"
        response = client.post(
            "/v1/orders",
            headers=_headers(token),
            json={
                "type": "online",
                "processing_mode": "automatic",
                "capture_mode": "automatic",
                "total_amount": amount,
                "description": "payment-canary",
                "external_reference": external_reference,
                "payer": {"email": _TEST_PAYER_EMAIL},
                "transactions": {
                    "payments": [
                        {
                            "amount": amount,
                            "payment_method": {
                                "id": _TEST_PAYMENT_METHOD,
                                "type": "credit_card",
                                "token": card_token,
                                "installments": 1,
                            },
                        }
                    ]
                },
            },
        )
        return require_json_object(
            response,
            what="order",
            secrets=(*secrets, card_token),
        )


def _payment(order: dict) -> dict:
    transactions = order.get("transactions")
    payments = transactions.get("payments") if isinstance(transactions, dict) else None
    if not isinstance(payments, list) or not payments or not isinstance(payments[0], dict):
        raise CheckFailure("Mercado Pago order did not return a payment.")
    return payments[0]


def _accredited(body: dict) -> bool:
    return body.get("status") == "processed" and body.get("status_detail") == "accredited"


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Idempotency-Key": uuid.uuid4().hex,
    }
