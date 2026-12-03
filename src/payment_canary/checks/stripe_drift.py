"""Compare a webhook endpoint's api_version with the pinned config value.

The read accepts `rk_live_`, `rk_test_`, and `sk_test_`, and rejects `sk_live_`.
`WEBHOOK_URL` selects the endpoint when more than one is enabled. A single
enabled endpoint is used when `WEBHOOK_URL` is unset.
"""

from typing import Any

import stripe

from payment_canary.checks.base import CheckFailure
from payment_canary.clock import Clock, SystemClock
from payment_canary.config import Settings
from payment_canary.deliveries import same_webhook_url
from payment_canary.keys import KeyPurpose, StripeKeyError, validate_stripe_api_key
from payment_canary.models import CheckResult
from payment_canary.stripe_api import open_stripe_client, public_stripe_error

CHECK_NAME = "stripe.drift"
MAX_PAGES = 5


class StripeDriftCheck:
    name = CHECK_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Clock | None = None,
    ) -> None:
        self._settings = settings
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
        pinned = self._settings.stripe.api_version
        if not pinned:
            raise CheckFailure(
                "PAYMENT_CANARY_STRIPE_API_VERSION is empty. Set the pinned Stripe API version."
            )
        try:
            api_key = validate_stripe_api_key(
                self._settings.stripe.api_key,
                purpose=KeyPurpose.LIVE_READ,
            )
        except StripeKeyError as exc:
            raise CheckFailure(str(exc)) from exc
        client, http_client = open_stripe_client(
            api_key, self._settings.stripe.http_timeout_seconds
        )
        try:
            endpoint = self._select(client, api_key)
        finally:
            from payment_canary.checks.stripe_roundtrip import _close_http_client

            _close_http_client(http_client)
        if getattr(endpoint, "livemode", None) is True and not api_key.startswith("rk_live_"):
            raise CheckFailure(
                f"Webhook endpoint {endpoint.id} is livemode. payment-canary stopped."
            )
        actual = getattr(endpoint, "api_version", None)
        if actual != pinned:
            shown = actual if isinstance(actual, str) and actual else "unset"
            raise CheckFailure(
                f"Webhook endpoint {endpoint.id} api_version is {shown}; expected {pinned}."
            )
        return f"Webhook endpoint {endpoint.id} api_version is {pinned}."

    def _select(self, client: stripe.StripeClient, api_key: str) -> Any:
        enabled = [
            item
            for item in self._list_endpoints(client, api_key)
            if getattr(item, "status", None) == "enabled"
        ]
        webhook_url = self._settings.webhook.url
        if webhook_url:
            matches = [
                item
                for item in enabled
                if same_webhook_url(str(getattr(item, "url", "")), webhook_url)
            ]
            if len(matches) == 1:
                return matches[0]
            if not matches:
                raise CheckFailure("WEBHOOK_URL does not match an enabled webhook endpoint.")
            raise CheckFailure("WEBHOOK_URL matches more than one enabled webhook endpoint.")
        if len(enabled) == 1:
            return enabled[0]
        if not enabled:
            raise CheckFailure("No enabled webhook endpoint to compare.")
        raise CheckFailure("More than one enabled webhook endpoint. Set WEBHOOK_URL to choose one.")

    def _list_endpoints(self, client: stripe.StripeClient, api_key: str) -> list[Any]:
        collected: list[Any] = []
        starting_after: str | None = None
        for _ in range(MAX_PAGES):
            params: dict[str, Any] = {"limit": 100}
            if starting_after is not None:
                params["starting_after"] = starting_after
            try:
                page = client.v1.webhook_endpoints.list(params)
            except stripe.StripeError as exc:
                raise CheckFailure(
                    "Stripe error while listing webhook endpoints: "
                    + public_stripe_error(exc, api_key)
                ) from exc
            data = list(getattr(page, "data", []) or [])
            collected.extend(data)
            if not data or not getattr(page, "has_more", False):
                return collected
            last_id = getattr(data[-1], "id", None)
            if not isinstance(last_id, str) or not last_id:
                return collected
            starting_after = last_id
        return collected
