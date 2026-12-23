"""Configuration from environment variables."""

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_AMOUNT = 50
DEFAULT_MP_AMOUNT = 50
DEFAULT_CURRENCY = "usd"
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
DEFAULT_HTTP_TIMEOUT_SECONDS = 20.0
DEFAULT_EXPECTED_STATUS = "succeeded"

MAX_AMOUNT = 2000
MAX_TIMEOUT_SECONDS = 900.0
MAX_POLL_INTERVAL_SECONDS = 120.0
MAX_HTTP_TIMEOUT_SECONDS = 120.0

_CURRENCY = re.compile(r"[a-z]{3}")


class ConfigError(Exception):
    """The configuration cannot be used. The message is safe to show."""


@dataclass(frozen=True)
class StripeSettings:
    api_key: str
    amount: int
    currency: str
    timeout_seconds: float
    poll_interval_seconds: float
    http_timeout_seconds: float
    api_version: str


@dataclass(frozen=True)
class WebhookSettings:
    url: str
    replay_url: str
    secret: str
    state_url: str
    state_token: str
    event_id: str
    payment_intent_id: str
    replay_payment_intent_id: str
    concurrent_replay_payment_intent_id: str
    expected_status: str

    def replay_url_name(self) -> str:
        """Name of the setting that supplied the replay URL, for error text."""
        if self.replay_url != self.url:
            return "REPLAY_WEBHOOK_URL"
        return "WEBHOOK_URL"


@dataclass(frozen=True)
class MercadoPagoSettings:
    access_token: str
    webhook_secret: str
    webhook_url: str
    payment_id: str
    external_reference: str
    amount: int

    @property
    def enabled(self) -> bool:
        return bool(self.access_token.strip())


@dataclass(frozen=True)
class Settings:
    stripe: StripeSettings
    webhook: WebhookSettings
    slack_webhook_url: str
    mp: MercadoPagoSettings
    offline: bool

    def runs_stripe_checks(self) -> bool:
        """Stripe is selected when its key is set, or when Mercado Pago is not.

        An empty ``STRIPE_API_KEY`` together with ``MP_ACCESS_TOKEN`` is a
        Mercado Pago-only run. An empty key and no Mercado Pago token still
        selects Stripe, so ``run`` fails before any provider call.
        """
        if self.stripe.api_key.strip():
            return True
        return not self.mp.enabled

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env
        return cls(
            stripe=StripeSettings(
                api_key=source.get("STRIPE_API_KEY", ""),
                amount=_amount(source.get("PAYMENT_CANARY_AMOUNT")),
                currency=_currency(source.get("PAYMENT_CANARY_CURRENCY")),
                timeout_seconds=_bounded_float(
                    "PAYMENT_CANARY_TIMEOUT_SECONDS",
                    source.get("PAYMENT_CANARY_TIMEOUT_SECONDS"),
                    default=DEFAULT_TIMEOUT_SECONDS,
                    maximum=MAX_TIMEOUT_SECONDS,
                ),
                poll_interval_seconds=_bounded_float(
                    "PAYMENT_CANARY_POLL_INTERVAL_SECONDS",
                    source.get("PAYMENT_CANARY_POLL_INTERVAL_SECONDS"),
                    default=DEFAULT_POLL_INTERVAL_SECONDS,
                    maximum=MAX_POLL_INTERVAL_SECONDS,
                ),
                http_timeout_seconds=_bounded_float(
                    "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS",
                    source.get("PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS"),
                    default=DEFAULT_HTTP_TIMEOUT_SECONDS,
                    maximum=MAX_HTTP_TIMEOUT_SECONDS,
                ),
                api_version=source.get("PAYMENT_CANARY_STRIPE_API_VERSION", "").strip(),
            ),
            webhook=WebhookSettings(
                url=(webhook_url := source.get("WEBHOOK_URL", "").strip()),
                replay_url=source.get("REPLAY_WEBHOOK_URL", "").strip() or webhook_url,
                secret=source.get("STRIPE_WEBHOOK_SECRET", "").strip(),
                state_url=source.get("STATE_URL", "").strip(),
                state_token=_state_token(source.get("STATE_TOKEN")),
                event_id=source.get("PAYMENT_CANARY_EVENT_ID", "").strip(),
                payment_intent_id=source.get("PAYMENT_CANARY_PAYMENT_INTENT_ID", "").strip(),
                replay_payment_intent_id=source.get(
                    "PAYMENT_CANARY_REPLAY_PAYMENT_INTENT_ID", ""
                ).strip(),
                concurrent_replay_payment_intent_id=source.get(
                    "PAYMENT_CANARY_CONCURRENT_REPLAY_PAYMENT_INTENT_ID", ""
                ).strip(),
                expected_status=_expected_status(source.get("PAYMENT_CANARY_EXPECTED_STATUS")),
            ),
            slack_webhook_url=source.get("SLACK_WEBHOOK_URL", "").strip(),
            offline=_offline_flag(source.get("PAYMENT_CANARY_OFFLINE")),
            mp=MercadoPagoSettings(
                access_token=source.get("MP_ACCESS_TOKEN", "").strip(),
                webhook_secret=source.get("MP_WEBHOOK_SECRET", "").strip(),
                webhook_url=source.get("MP_WEBHOOK_URL", "").strip(),
                payment_id=source.get("MP_PAYMENT_ID", "").strip(),
                external_reference=source.get("MP_EXTERNAL_REFERENCE", "").strip(),
                amount=_mp_amount(source.get("PAYMENT_CANARY_MP_AMOUNT")),
            ),
        )


def _offline_flag(raw: str | None) -> bool:
    """`PAYMENT_CANARY_OFFLINE` is off unless it is exactly `1`.

    Empty and `0` keep the default Stripe test-mode run. Any other value is
    rejected so a typo cannot silently leave offline mode on or off.
    """
    if raw is None or raw.strip() == "":
        return False
    value = raw.strip()
    if value == "1":
        return True
    if value == "0":
        return False
    raise ConfigError(f"PAYMENT_CANARY_OFFLINE must be 1 or 0. Got: {raw!r}.")


def _state_token(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return ""
    value = raw.strip()
    if not value.isascii() or any(char.isspace() for char in value):
        raise ConfigError("STATE_TOKEN must be a single token with no spaces.")
    if value.lower().startswith("bearer"):
        raise ConfigError("STATE_TOKEN must be the secret only, without a Bearer prefix.")
    return value


def _expected_status(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return DEFAULT_EXPECTED_STATUS
    value = raw.strip()
    if len(value) > 64 or any(char.isspace() for char in value):
        raise ConfigError(
            "PAYMENT_CANARY_EXPECTED_STATUS must be a single token of at most 64 characters."
        )
    return value


def _amount(raw: str | None) -> int:
    if raw is None or raw.strip() == "":
        return DEFAULT_AMOUNT
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"PAYMENT_CANARY_AMOUNT must be an integer. Got: {raw!r}.") from exc
    if value < 1 or value > MAX_AMOUNT:
        raise ConfigError(
            f"PAYMENT_CANARY_AMOUNT must be between 1 and {MAX_AMOUNT} (minor units)."
        )
    return value


def _mp_amount(raw: str | None) -> int:
    if raw is None or raw.strip() == "":
        return DEFAULT_MP_AMOUNT
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"PAYMENT_CANARY_MP_AMOUNT must be an integer. Got: {raw!r}.") from exc
    if value < 1 or value > MAX_AMOUNT:
        raise ConfigError(
            f"PAYMENT_CANARY_MP_AMOUNT must be between 1 and {MAX_AMOUNT} (major units)."
        )
    return value


def _currency(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return DEFAULT_CURRENCY
    value = raw.strip().lower()
    if _CURRENCY.fullmatch(value) is None:
        raise ConfigError("PAYMENT_CANARY_CURRENCY must be a 3-letter ISO code.")
    return value


def _bounded_float(name: str, raw: str | None, *, default: float, maximum: float) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number. Got: {raw!r}.") from exc
    if not math.isfinite(value) or value <= 0 or value > maximum:
        raise ConfigError(f"{name} must be greater than 0 and at most {maximum:g}.")
    return value
