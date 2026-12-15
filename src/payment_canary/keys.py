"""Stripe API key validation.

`PAYMENT_CREATE` (commands that create payments) accepts only `sk_test_` and `rk_test_`.
`LIVE_READ` is ready for a later command: it accepts those test keys and also a
restricted `rk_live_` key. `sk_live_` is rejected in both modes.
"""

from enum import StrEnum

_TEST_PREFIXES = ("sk_test_", "rk_test_")
_LIVE_READ_PREFIXES = ("sk_test_", "rk_test_", "rk_live_")
_MIN_SECRET_LENGTH = 8


class KeyPurpose(StrEnum):
    PAYMENT_CREATE = "payment_create"
    LIVE_READ = "live_read"


class StripeKeyError(Exception):
    """The key cannot be used for the requested purpose. The message is safe to show."""


def reject_live_stripe_key(api_key: str) -> None:
    """Reject `sk_live_` and `rk_live_` before a run starts.

    An empty key is left for the check that needs it. The error names the
    prefix and does not include the key.
    """
    if api_key is None or not str(api_key).strip():
        return
    key = _normalize(str(api_key))
    prefix = next((item for item in ("sk_live_", "rk_live_") if key.startswith(item)), None)
    if prefix is None:
        return
    raise StripeKeyError(
        f"STRIPE_API_KEY rejected (prefix {prefix}). "
        "A run only accepts test keys sk_test_ or rk_test_. "
        "sk_live_ and rk_live_ keys are not allowed."
    )


def validate_stripe_api_key(api_key: str, *, purpose: KeyPurpose) -> str:
    """Return the normalized key or raise `StripeKeyError` without revealing the secret."""
    if api_key is None or not str(api_key).strip():
        raise StripeKeyError(
            "STRIPE_API_KEY is required when Stripe checks run. It is empty. "
            "Set a test key (sk_test_ or rk_test_)."
        )

    key = _normalize(str(api_key))
    if key.startswith("sk_live_"):
        raise StripeKeyError(_live_secret_rejected(purpose))
    if purpose is KeyPurpose.PAYMENT_CREATE and key.startswith("rk_live_"):
        raise StripeKeyError(
            "STRIPE_API_KEY rejected (prefix rk_live_). This command creates payments "
            "and only accepts test keys sk_test_ or rk_test_. sk_live_ and rk_live_ "
            "keys are not allowed to create payments."
        )

    allowed = _prefixes(purpose)
    prefix = next((item for item in allowed if key.startswith(item)), None)
    if prefix is None:
        allowed_text = ", ".join(allowed)
        raise StripeKeyError(
            f"STRIPE_API_KEY is not valid for {purpose.value}. Accepted prefixes: {allowed_text}."
        )

    secret = key[len(prefix) :]
    if len(secret) < _MIN_SECRET_LENGTH or not _secret_is_safe(secret):
        raise StripeKeyError(
            "STRIPE_API_KEY has an invalid format "
            "(recognized prefix, but the secret is missing or contains spaces)."
        )
    return key


def _prefixes(purpose: KeyPurpose) -> tuple[str, ...]:
    if purpose is KeyPurpose.PAYMENT_CREATE:
        return _TEST_PREFIXES
    if purpose is KeyPurpose.LIVE_READ:
        return _LIVE_READ_PREFIXES
    raise StripeKeyError(f"Unknown key purpose: {purpose!r}.")


def _live_secret_rejected(purpose: KeyPurpose) -> str:
    if purpose is KeyPurpose.LIVE_READ:
        return (
            "STRIPE_API_KEY rejected (prefix sk_live_). Live reads only accept a "
            "restricted rk_live_ key (or a test key sk_test_ / rk_test_). A secret "
            "sk_live_ key is not allowed."
        )
    return (
        "STRIPE_API_KEY rejected (prefix sk_live_). This command creates payments "
        "and only accepts test keys sk_test_ or rk_test_. sk_live_ and rk_live_ "
        "keys are not allowed to create payments."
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
