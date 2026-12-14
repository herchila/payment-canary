"""Mercado Pago access-token checks.

Creating a payment accepts a legacy `TEST-` token, or `APP_USR-` only when
`GET /users/me` returns `tags` containing `test_user`. Production credentials
use the same `APP_USR-` prefix, so any other token is refused before a POST.
The token is never logged.

Reads (search, and a replay that does not create a payment) also accept
`APP_USR-`. That path does not create a payment. `live_mode` true is accepted
only when this call confirmed `test_user`.
"""

from dataclasses import dataclass

import httpx

_TEST_PREFIX = "TEST-"
_APP_PREFIX = "APP_USR-"
_MIN_SECRET = 8
_TEST_USER_TAG = "test_user"


class MpCredentialError(Exception):
    """The access token cannot be used. The message does not include the token."""


@dataclass(frozen=True)
class MpAccess:
    """Bearer token, and whether `GET /users/me` confirmed a test user."""

    token: str
    confirmed_test_user: bool


def validate_mp_access_token(
    token: str,
    *,
    creates_payment: bool,
    client: httpx.Client | None = None,
) -> MpAccess:
    """Return the token to send as `Authorization: Bearer`.

    `creates_payment` is true only for a call that can create a charge.
    `APP_USR-` on that path is refused, before any POST, unless `/users/me`
    tags include `test_user`. A read may pass `client` to record that fact.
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
    test_prefix = _has_prefix(key, _TEST_PREFIX)
    app_prefix = _has_prefix(key, _APP_PREFIX)
    if creates_payment:
        if test_prefix:
            return MpAccess(key, confirmed_test_user=False)
        if app_prefix and _confirm_test_user(client, key):
            return MpAccess(key, confirmed_test_user=True)
        raise MpCredentialError(
            "MP_ACCESS_TOKEN was rejected before creating a payment. "
            "Only a TEST- access token, or an APP_USR- token whose "
            "GET /users/me tags include test_user, is accepted."
        )
    if test_prefix or app_prefix:
        confirmed = False
        if app_prefix and client is not None:
            confirmed = _confirm_test_user(client, key, required=False)
        return MpAccess(key, confirmed_test_user=confirmed)
    raise MpCredentialError(
        "MP_ACCESS_TOKEN must be a TEST- or APP_USR- access token. "
        "The value was rejected and was not sent."
    )


def _confirm_test_user(
    client: httpx.Client | None,
    token: str,
    *,
    required: bool = True,
) -> bool:
    """True when `GET /users/me` tags include `test_user`. The token is not logged."""
    if client is None:
        return _unconfirmed(
            "APP_USR- requires GET /users/me before any payment is created.",
            required,
        )
    try:
        response = client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return _unconfirmed("GET /users/me failed.", required)
    if response.status_code != 200:
        return _unconfirmed(f"GET /users/me returned HTTP {response.status_code}.", required)
    try:
        body = response.json()
    except ValueError:
        body = None
    tags = body.get("tags") if isinstance(body, dict) else None
    if isinstance(tags, list) and any(tag == _TEST_USER_TAG for tag in tags):
        return True
    return _unconfirmed("GET /users/me did not return a tags list containing test_user.", required)


def _unconfirmed(detail: str, required: bool) -> bool:
    if not required:
        return False
    raise MpCredentialError(
        f"MP_ACCESS_TOKEN was rejected before creating a payment. {detail} No payment was created."
    )


def _has_prefix(key: str, prefix: str) -> bool:
    return key.startswith(prefix) and len(key) >= len(prefix) + _MIN_SECRET
