"""Compare Mercado Pago payments from the last 24 hours with STATE_URL.

Search uses `range=date_created`. Each payment's `external_reference` is loaded
with `GET {STATE_URL}?provider=mercadopago&ref=<external_reference>`. A missing
record (`applied` 0 or a non-2xx response) or a `status` that differs from the
payment fails the check. `live_mode` true fails the check unless `GET /users/me`
confirmed `test_user` for an `APP_USR-` token. Without `STATE_URL` the check is
skipped and does not call Mercado Pago.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

from payment_canary.checks.base import CheckFailure, CheckUnverified
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.mp_http import open_mp_client, public_mp_error, require_json_object
from payment_canary.mp_keys import MpCredentialError, validate_mp_access_token
from payment_canary.state import fetch_payment_state
from payment_canary.webhooks import require_http_url

CHECK_NAME = "mp.reconcile"
_PROVIDER = "mercadopago"
_PAGE_SIZE = 50
_MAX_PAGES = 10
_WINDOW = timedelta(hours=24)


class MercadoPagoReconcileCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Clock | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or SystemClock()
        self._now = now or time.time

    def run(self) -> CheckResult:
        started = self._clock.monotonic()
        try:
            detail, skipped = self._execute()
            ok = not skipped
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
            skipped = False
        return CheckResult(
            name=self.name,
            ok=ok,
            detail=detail,
            duration_seconds=max(0.0, self._clock.monotonic() - started),
            skipped=skipped,
        )

    def _execute(self) -> tuple[str, bool]:
        if not self._settings.webhook.state_url:
            return (
                "Skipped: STATE_URL is not set, so payments cannot be reconciled.",
                True,
            )
        require_http_url(self._settings.webhook.state_url, "STATE_URL")
        end = datetime.fromtimestamp(self._now(), tz=UTC)
        begin = end - _WINDOW
        timeout = self._settings.stripe.http_timeout_seconds
        secret = self._settings.mp.access_token
        try:
            with open_mp_client(timeout) as client:
                try:
                    access = validate_mp_access_token(
                        secret,
                        creates_payment=False,
                        client=client,
                    )
                except MpCredentialError as exc:
                    raise CheckFailure(str(exc)) from exc
                secret = access.token
                payments = self._search(client, access.token, begin=begin, end=end)
                problems = self._compare(
                    client,
                    payments,
                    confirmed_test_user=access.confirmed_test_user,
                )
        except httpx.HTTPError as exc:
            raise CheckFailure(
                "Mercado Pago search failed: " + public_mp_error(exc, secret)
            ) from exc
        if problems:
            shown = "; ".join(problems[:5])
            extra = "" if len(problems) <= 5 else f" (+{len(problems) - 5} more)"
            raise CheckFailure(shown + extra)
        if not payments:
            return ("No payments in the last 24 hours.", False)
        return (
            f"Checked {len(payments)} payments from the last 24 hours; "
            "each external_reference matches STATE_URL.",
            False,
        )

    def _search(
        self,
        client: httpx.Client,
        token: str,
        *,
        begin: datetime,
        end: datetime,
    ) -> list[dict]:
        collected: list[dict] = []
        offset = 0
        total = 0
        for _page in range(_MAX_PAGES):
            response = client.get(
                "/v1/payments/search",
                headers={"Authorization": f"Bearer {token}"},
                params={
                    "sort": "date_created",
                    "criteria": "desc",
                    "range": "date_created",
                    "begin_date": _stamp(begin),
                    "end_date": _stamp(end),
                    "limit": str(_PAGE_SIZE),
                    "offset": str(offset),
                },
            )
            body = require_json_object(response, what="payment search", secrets=(token,))
            results = body.get("results")
            if not isinstance(results, list):
                raise CheckFailure("Mercado Pago payment search did not return results.")
            paging = body.get("paging")
            if isinstance(paging, dict) and isinstance(paging.get("total"), int):
                total = paging["total"]
            else:
                total = offset + len(results)
            for item in results:
                if not isinstance(item, dict):
                    raise CheckFailure("Mercado Pago payment search returned a non-object.")
                collected.append(item)
            offset += len(results)
            if not results or offset >= total:
                return collected
        raise CheckFailure(
            f"Mercado Pago returned more than {_MAX_PAGES * _PAGE_SIZE} payments "
            "in the last 24 hours. Narrow the account before reconciling."
        )

    def _compare(
        self,
        client: httpx.Client,
        payments: list[dict],
        *,
        confirmed_test_user: bool,
    ) -> list[str]:
        problems: list[str] = []
        state_url = self._settings.webhook.state_url
        for payment in payments:
            payment_id = payment.get("id", "?")
            if payment.get("live_mode") is True and not confirmed_test_user:
                problems.append(f"payment {payment_id} has live_mode true.")
                continue
            reference = payment.get("external_reference")
            if not isinstance(reference, str) or not reference.strip():
                problems.append(f"payment {payment_id} has no external_reference.")
                continue
            status = payment.get("status")
            if not isinstance(status, str) or not status:
                problems.append(f"payment {payment_id} has no status.")
                continue
            try:
                state = fetch_payment_state(
                    client,
                    state_url,
                    provider=_PROVIDER,
                    ref=reference,
                    token=self._settings.webhook.state_token,
                )
            except (CheckFailure, CheckUnverified) as exc:
                problems.append(f"external_reference {reference} is missing: {exc}")
                continue
            if state.applied == 0:
                problems.append(
                    f"external_reference {reference} is missing from STATE_URL (applied 0)."
                )
                continue
            if state.status != status:
                problems.append(
                    f"external_reference {reference} status is {state.status} "
                    f"in STATE_URL and {status} in Mercado Pago."
                )
        return problems


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000+00:00")
