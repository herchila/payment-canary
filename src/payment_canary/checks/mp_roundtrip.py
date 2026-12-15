"""Create one approved Mercado Pago test order via `POST /v1/orders`.

`POST /v1/payments` returns 401 for Checkout Pro test tokens. The amount is
`PAYMENT_CANARY_MP_AMOUNT` in major units (default `"50.00"`), not the Stripe
minor-unit amount. The minimum Mercado Pago accepts depends on the account
and currency. On the 2026-12-14 sandbox run, `1` was rejected and `5`, `10`,
and `50` ARS were accepted. Cardholder `APRO`. `TEST-` is legacy. `APP_USR-` requires
`GET /users/me` tag `test_user` before any POST. Card-token and order requests
send `X-Idempotency-Key`. The Orders transaction id (`PAY01...`) is not the
webhook id. After the order is processed, `GET /v1/payments/search` resolves
the numeric Payments id. `live_mode: true` fails unless that call confirmed
`test_user`.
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
# Search is eventually consistent. Empty results are retried inside this budget.
_SEARCH_BUDGET_SECONDS = 10.0
_SEARCH_BACKOFF_SECONDS = 0.25
# https://www.mercadopago.com.ar/developers/en/reference/online-payments/checkout-api-payments/search-payments/get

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
                _require_processed_order(
                    order,
                    external_reference,
                    confirmed_test_user=access.confirmed_test_user,
                )
                payment_id = self._numeric_payment_id(
                    client,
                    token,
                    (*secrets, card_token),
                    external_reference,
                    confirmed_test_user=access.confirmed_test_user,
                )
        except httpx.HTTPError as exc:
            raise CheckFailure(
                "Mercado Pago request failed: " + public_mp_error(exc, *secrets)
            ) from exc
        self._catalog.mp_payment_id = payment_id
        self._catalog.mp_external_reference = external_reference
        return (
            f"Created payment {payment_id} with external_reference {external_reference}; "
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
        amount = f"{self._settings.mp.amount}.00"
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
        if _rejected_amount(response):
            raise CheckFailure(
                "Mercado Pago order returned HTTP 400: invalid_transaction_amount. "
                "PAYMENT_CANARY_MP_AMOUNT was not accepted. "
                "The minimum depends on the account and currency."
            )
        return require_json_object(
            response,
            what="order",
            secrets=(*secrets, card_token),
        )

    def _numeric_payment_id(
        self,
        client: httpx.Client,
        token: str,
        secrets: tuple[str, ...],
        external_reference: str,
        *,
        confirmed_test_user: bool,
    ) -> str:
        deadline = self._clock.monotonic() + _SEARCH_BUDGET_SECONDS
        backoff = _SEARCH_BACKOFF_SECONDS
        reason = (
            "Mercado Pago payment search returned no payment for "
            f"external_reference {external_reference}."
        )
        while True:
            response = client.get(
                "/v1/payments/search",
                headers={"Authorization": f"Bearer {token}"},
                params={
                    "sort": "date_created",
                    "criteria": "desc",
                    "external_reference": external_reference,
                },
            )
            body = require_json_object(response, what="payment search", secrets=secrets)
            payment_id, reason, retry = _search_payment(
                body,
                external_reference,
                confirmed_test_user=confirmed_test_user,
            )
            if payment_id is not None:
                return payment_id
            if not retry or self._clock.monotonic() >= deadline:
                raise CheckFailure(reason)
            remaining = deadline - self._clock.monotonic()
            self._clock.sleep(min(backoff, remaining))
            backoff = min(backoff * 2, 2.0)


def _rejected_amount(response: httpx.Response) -> bool:
    if response.status_code != 400:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("error") == "invalid_transaction_amount"


def _require_processed_order(
    order: dict,
    external_reference: str,
    *,
    confirmed_test_user: bool,
) -> None:
    payment = _payment(order)
    payment_id = payment.get("id")
    if not isinstance(payment_id, int | str) or str(payment_id).strip() == "":
        raise CheckFailure("Mercado Pago did not return a payment id.")
    payment_id_text = str(payment_id).strip()
    live_mode = order.get("live_mode") is True or payment.get("live_mode") is True
    if live_mode and not confirmed_test_user:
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


def _search_payment(
    body: dict,
    external_reference: str,
    *,
    confirmed_test_user: bool,
) -> tuple[str | None, str, bool]:
    """Return `(numeric id, failure, retry)`. Retry only while no row is visible."""
    results = body.get("results")
    if not isinstance(results, list):
        return None, "Mercado Pago payment search did not return results.", False
    missing = (
        "Mercado Pago payment search returned no payment for "
        f"external_reference {external_reference}."
    )
    if not results:
        return None, missing, True
    paging = body.get("paging")
    total = paging.get("total") if isinstance(paging, dict) else None
    if isinstance(total, bool):
        total = None
    count = total if isinstance(total, int) else len(results)
    if count != 1 or len(results) != 1 or not isinstance(results[0], dict):
        return (
            None,
            "Mercado Pago payment search returned "
            f"{count} payments for external_reference {external_reference}; "
            "expected exactly one.",
            False,
        )
    payment = results[0]
    payment_id = _digits(payment.get("id"))
    if payment_id is None:
        return (
            None,
            f"Mercado Pago payment search returned a non-numeric payment id {payment.get('id')!r}.",
            False,
        )
    if payment.get("external_reference") != external_reference:
        return None, "Mercado Pago payment search external_reference does not match.", False
    if payment.get("status") != "approved":
        return (
            None,
            f"Payment {payment_id} status is {payment.get('status')!s}; expected approved.",
            False,
        )
    if payment.get("live_mode") is True and not confirmed_test_user:
        return (
            None,
            f"Payment {payment_id} was created with live_mode true. "
            "Refusing to treat it as a test payment. "
            "The account was not confirmed as test_user.",
            False,
        )
    return payment_id, "", False


def _digits(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.isdigit():
        number = int(value)
    else:
        return None
    if number < 1 or str(number) != str(value):
        return None
    return str(number)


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
