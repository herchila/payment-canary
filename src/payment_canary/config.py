"""Configuración por variables de entorno."""

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_AMOUNT = 50
DEFAULT_CURRENCY = "usd"
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
DEFAULT_HTTP_TIMEOUT_SECONDS = 20.0

MAX_AMOUNT = 2000
MAX_TIMEOUT_SECONDS = 900.0
MAX_POLL_INTERVAL_SECONDS = 120.0
MAX_HTTP_TIMEOUT_SECONDS = 120.0

_CURRENCY = re.compile(r"[a-z]{3}")


class ConfigError(Exception):
    """La configuración no se puede usar. El mensaje es público."""


@dataclass(frozen=True)
class StripeSettings:
    api_key: str
    amount: int
    currency: str
    timeout_seconds: float
    poll_interval_seconds: float
    http_timeout_seconds: float


@dataclass(frozen=True)
class Settings:
    stripe: StripeSettings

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
            )
        )


def _amount(raw: str | None) -> int:
    if raw is None or raw.strip() == "":
        return DEFAULT_AMOUNT
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"PAYMENT_CANARY_AMOUNT debe ser un entero. Recibido: {raw!r}.") from exc
    if value < 1 or value > MAX_AMOUNT:
        raise ConfigError(
            f"PAYMENT_CANARY_AMOUNT debe estar entre 1 y {MAX_AMOUNT} (unidad mínima)."
        )
    return value


def _currency(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return DEFAULT_CURRENCY
    value = raw.strip().lower()
    if _CURRENCY.fullmatch(value) is None:
        raise ConfigError("PAYMENT_CANARY_CURRENCY debe ser un código ISO de 3 letras.")
    return value


def _bounded_float(name: str, raw: str | None, *, default: float, maximum: float) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} debe ser un número. Recibido: {raw!r}.") from exc
    if not math.isfinite(value) or value <= 0 or value > maximum:
        raise ConfigError(f"{name} debe ser mayor que 0 y como máximo {maximum:g}.")
    return value
