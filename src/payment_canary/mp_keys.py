"""Mercado Pago access-token checks.

Creating a payment accepts only a `TEST-` access token. Mercado Pago's Checkout
API credentials page says the test access token for those integrations starts
with `APP_USR`, and production credentials use the same prefix, so the two
cannot be told apart. The Payments API still documents a `TEST-` token that is
valid only for test charges. `APP_USR-` is refused before any payment is created.

Reads (search, and a replay that does not create a payment) also accept
`APP_USR-`. That path never calls `POST /v1/payments`. A production `APP_USR-`
token is not distinguishable from a test-tab token on a read either; search
still rejects any payment whose `live_mode` is true.
"""

_TEST_PREFIX = "TEST-"
_APP_PREFIX = "APP_USR-"
_MIN_SECRET = 8


class MpCredentialError(Exception):
    """The access token cannot be used. The message does not include the token."""


def validate_mp_access_token(token: str, *, creates_payment: bool) -> str:
    """Return the token to send as `Authorization: Bearer`.

    `creates_payment` is true only for a call that can create a charge.
    """
    if not isinstance(token, str) or not token.strip():
        raise MpCredentialError(
            "MP_ACCESS_TOKEN is empty. Set a Mercado Pago test access token (TEST-)."
        )
    key = token.strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    if not key.isascii() or any(char.isspace() for char in key):
        raise MpCredentialError("MP_ACCESS_TOKEN has an invalid format.")
    if creates_payment:
        if not _has_prefix(key, _TEST_PREFIX):
            raise MpCredentialError(
                "MP_ACCESS_TOKEN was rejected before creating a payment. "
                "Only a TEST- access token is accepted. "
                "APP_USR- is refused because Mercado Pago uses that prefix for both "
                "test credentials and production credentials, so they cannot be "
                "distinguished before a payment is created."
            )
        return key
    if _has_prefix(key, _TEST_PREFIX) or _has_prefix(key, _APP_PREFIX):
        return key
    raise MpCredentialError(
        "MP_ACCESS_TOKEN must be a TEST- or APP_USR- access token. "
        "The value was rejected and was not sent."
    )


def _has_prefix(key: str, prefix: str) -> bool:
    return key.startswith(prefix) and len(key) >= len(prefix) + _MIN_SECRET
