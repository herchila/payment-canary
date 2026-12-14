"""POST one Mercado Pago payment notification to the webhook twice.

The body, `x-request-id`, and `x-signature` are identical on both calls. The
manifest is `id:<data.id>;request-id:<x-request-id>;ts:<ts>;`. `data.id` is the
Mercado Pago payment id. `STATE_URL` is queried with `provider=mercadopago` and
`ref` set to the payment's `external_reference`. The check reads `STATE_URL`
before the posts and again after them. It is ok when deliveries increased by
at least 2, applied increased by at most 1, and applied afterwards is at least
1. `applied` counts business-effect applications. A second application of an
already-approved payment increments it, and two of those during the replay
fail the check. Replaying an event the app already applied is ok. A 404
before the posts counts as 0 and 0. Without `STATE_URL` the delivery is
reported as unverified.
"""

import time
import uuid
from collections.abc import Callable

import httpx

from payment_canary.catalog import RunCatalog
from payment_canary.checks.base import CheckFailure, CheckUnverified
from payment_canary.checks.mp_roundtrip import MercadoPagoRoundtripCheck
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.mp_keys import MpCredentialError, validate_mp_access_token
from payment_canary.mp_signature import (
    build_notification,
    post_signed_notification,
    require_mp_webhook_secret,
)
from payment_canary.state import fetch_payment_state, require_idempotent_replay
from payment_canary.webhooks import require_http_url

CHECK_NAME = "mp.replay"
_PROVIDER = "mercadopago"


class MercadoPagoReplayCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        catalog: RunCatalog | None = None,
        clock: Clock | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog if catalog is not None else RunCatalog()
        self._clock = clock or SystemClock()
        self._now = now or time.time

    def run(self) -> CheckResult:
        started = self._clock.monotonic()
        try:
            detail = self._execute()
            ok = True
            unverified = False
        except CheckUnverified as exc:
            detail = str(exc)
            ok = False
            unverified = True
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
            unverified = False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, self._clock.monotonic() - started),
            unverified=unverified,
        )

    def _execute(self) -> str:
        url = require_http_url(self._settings.mp.webhook_url, "MP_WEBHOOK_URL")
        secret = require_mp_webhook_secret(self._settings.mp.webhook_secret)
        if self._settings.webhook.state_url:
            require_http_url(self._settings.webhook.state_url, "STATE_URL")
        payment_id, external_reference = self._payment()
        payload = build_notification(payment_id)
        request_id = str(uuid.uuid4())
        timestamp = int(self._now())
        timeout = self._settings.stripe.http_timeout_seconds
        state_url = self._settings.webhook.state_url
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            before = (
                fetch_payment_state(
                    client,
                    state_url,
                    provider=_PROVIDER,
                    ref=external_reference,
                    token=self._settings.webhook.state_token,
                    missing_is_zero=True,
                )
                if state_url
                else None
            )
            for attempt in (1, 2):
                post_signed_notification(
                    client,
                    url,
                    payload,
                    data_id=payment_id,
                    request_id=request_id,
                    timestamp=timestamp,
                    secret=secret,
                    attempt=attempt,
                )
            if before is None:
                raise CheckUnverified(
                    f"Delivered the notification twice (both 2xx) for {external_reference}. "
                    "STATE_URL is not set, so idempotency is unverified."
                )
            after = fetch_payment_state(
                client,
                state_url,
                provider=_PROVIDER,
                ref=external_reference,
                token=self._settings.webhook.state_token,
            )
        require_idempotent_replay(before, after)
        return (
            f"Delivered the notification twice for external_reference {external_reference}. "
            f"STATE_URL status is {after.status}. "
            f"Replay deliveries increased by {after.deliveries - before.deliveries} "
            f"and applied increased by {after.applied - before.applied}."
        )

    def _payment(self) -> tuple[str, str]:
        supplied_id = self._settings.mp.payment_id
        supplied_ref = self._settings.mp.external_reference
        if supplied_id or supplied_ref:
            if not supplied_id or not supplied_ref:
                raise CheckFailure(
                    "Set both MP_PAYMENT_ID and MP_EXTERNAL_REFERENCE, or leave both empty."
                )
            self._require_read_token()
            return _identifier(supplied_id, "MP_PAYMENT_ID"), _reference(supplied_ref)
        if self._catalog.mp_payment_id and self._catalog.mp_external_reference:
            return self._catalog.mp_payment_id, self._catalog.mp_external_reference
        if self._catalog.mp_roundtrip_attempted:
            raise CheckFailure(
                "The Mercado Pago round trip did not produce a payment. "
                "Fix that check or set MP_PAYMENT_ID and MP_EXTERNAL_REFERENCE."
            )
        outcome = MercadoPagoRoundtripCheck(
            self._settings,
            catalog=self._catalog,
            clock=self._clock,
        ).run()
        if (
            not outcome.ok
            or not self._catalog.mp_payment_id
            or not self._catalog.mp_external_reference
        ):
            raise CheckFailure(f"Round trip did not produce a payment: {outcome.detail}")
        return self._catalog.mp_payment_id, self._catalog.mp_external_reference

    def _require_read_token(self) -> None:
        try:
            validate_mp_access_token(self._settings.mp.access_token, creates_payment=False)
        except MpCredentialError as exc:
            raise CheckFailure(str(exc)) from exc


def _identifier(value: str, name: str) -> str:
    if len(value) > 64 or not value.isascii() or any(char.isspace() for char in value):
        raise CheckFailure(f"{name} is missing or invalid.")
    return value


def _reference(value: str) -> str:
    if len(value) > 256 or any(char.isspace() or ord(char) < 32 for char in value):
        raise CheckFailure("MP_EXTERNAL_REFERENCE is missing or invalid.")
    return value
