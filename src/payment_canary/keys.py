"""Validación de claves de Stripe.

`PAYMENT_CREATE` (comandos que crean pagos) solo acepta `sk_test_` y `rk_test_`.
`LIVE_READ` queda preparado para más adelante: acepta esas claves de test y
también una clave restringida `rk_live_`. `sk_live_` se rechaza en ambos modos.
"""

from enum import StrEnum

_TEST_PREFIXES = ("sk_test_", "rk_test_")
_LIVE_READ_PREFIXES = ("sk_test_", "rk_test_", "rk_live_")
_MIN_SECRET_LENGTH = 8


class KeyPurpose(StrEnum):
    PAYMENT_CREATE = "payment_create"
    LIVE_READ = "live_read"


class StripeKeyError(Exception):
    """La clave no se puede usar para el propósito pedido. El mensaje es público."""


def validate_stripe_api_key(api_key: str, *, purpose: KeyPurpose) -> str:
    """Devuelve la clave normalizada o lanza `StripeKeyError` sin revelar el secreto."""
    if api_key is None or not str(api_key).strip():
        raise StripeKeyError(
            "STRIPE_API_KEY está vacía. Definí una clave de test (sk_test_ o rk_test_)."
        )

    key = _normalize(str(api_key))
    if key.startswith("sk_live_"):
        raise StripeKeyError(_live_secret_rejected(purpose))
    if purpose is KeyPurpose.PAYMENT_CREATE and key.startswith("rk_live_"):
        raise StripeKeyError(
            "STRIPE_API_KEY rechazada (prefijo rk_live_). Este comando crea pagos y "
            "solo acepta claves de test sk_test_ o rk_test_. Las claves sk_live_ y "
            "rk_live_ están prohibidas para crear pagos."
        )

    allowed = _prefixes(purpose)
    prefix = next((item for item in allowed if key.startswith(item)), None)
    if prefix is None:
        allowed_text = ", ".join(allowed)
        raise StripeKeyError(
            f"STRIPE_API_KEY no es válida para {purpose.value}. Prefijos aceptados: {allowed_text}."
        )

    secret = key[len(prefix) :]
    if len(secret) < _MIN_SECRET_LENGTH or not _secret_is_safe(secret):
        raise StripeKeyError(
            "STRIPE_API_KEY tiene un formato inválido "
            "(prefijo reconocido, secreto ausente o con espacios)."
        )
    return key


def _prefixes(purpose: KeyPurpose) -> tuple[str, ...]:
    if purpose is KeyPurpose.PAYMENT_CREATE:
        return _TEST_PREFIXES
    if purpose is KeyPurpose.LIVE_READ:
        return _LIVE_READ_PREFIXES
    raise StripeKeyError(f"Propósito de clave desconocido: {purpose!r}.")


def _live_secret_rejected(purpose: KeyPurpose) -> str:
    if purpose is KeyPurpose.LIVE_READ:
        return (
            "STRIPE_API_KEY rechazada (prefijo sk_live_). La lectura en vivo solo "
            "acepta una clave restringida rk_live_ (o una clave de test sk_test_ / "
            "rk_test_). Una clave secreta sk_live_ no está permitida."
        )
    return (
        "STRIPE_API_KEY rechazada (prefijo sk_live_). Este comando crea pagos y "
        "solo acepta claves de test sk_test_ o rk_test_. Las claves sk_live_ y "
        "rk_live_ están prohibidas para crear pagos."
    )


def _normalize(api_key: str) -> str:
    key = api_key.strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def _secret_is_safe(secret: str) -> bool:
    if not secret.isascii():
        return False
    return all(char.isprintable() and not char.isspace() for char in secret)
