import pytest

from payment_canary.keys import (
    KeyPurpose,
    StripeKeyError,
    reject_live_stripe_key,
    validate_stripe_api_key,
)
from tests.stripe_fixtures import RK_LIVE, RK_TEST, SK_LIVE, SK_TEST


def test_payment_create_accepts_test_secret_and_restricted_keys() -> None:
    assert validate_stripe_api_key(SK_TEST, purpose=KeyPurpose.PAYMENT_CREATE) == SK_TEST
    assert validate_stripe_api_key(f"  Bearer {RK_TEST}  ", purpose=KeyPurpose.PAYMENT_CREATE) == (
        RK_TEST
    )


@pytest.mark.parametrize("api_key", [SK_LIVE, RK_LIVE, f"Bearer {SK_LIVE}", f"bearer {RK_LIVE}"])
def test_payment_create_rejects_live_keys(api_key: str) -> None:
    with pytest.raises(StripeKeyError) as caught:
        validate_stripe_api_key(api_key, purpose=KeyPurpose.PAYMENT_CREATE)
    message = str(caught.value)
    assert "rejected" in message
    assert api_key.replace("Bearer ", "").replace("bearer ", "").strip() not in message
    assert "sk_test_" in message


def test_payment_create_rejects_other_prefixes_and_empty_values() -> None:
    with pytest.raises(StripeKeyError, match="empty"):
        validate_stripe_api_key("   ", purpose=KeyPurpose.PAYMENT_CREATE)
    with pytest.raises(StripeKeyError, match="not valid"):
        validate_stripe_api_key(
            "pk_test_512345678901234567890abc",
            purpose=KeyPurpose.PAYMENT_CREATE,
        )
    with pytest.raises(StripeKeyError, match="invalid format"):
        validate_stripe_api_key("sk_test_short", purpose=KeyPurpose.PAYMENT_CREATE)
    with pytest.raises(StripeKeyError, match="invalid format"):
        validate_stripe_api_key("sk_test_12345678 9", purpose=KeyPurpose.PAYMENT_CREATE)


@pytest.mark.parametrize("api_key", [SK_LIVE, RK_LIVE, f"Bearer {SK_LIVE}", f"  {RK_LIVE}  "])
def test_run_start_rejects_live_keys_without_echoing_them(api_key: str) -> None:
    with pytest.raises(StripeKeyError) as caught:
        reject_live_stripe_key(api_key)
    message = str(caught.value)
    assert "rejected" in message
    assert "sk_test_" in message
    assert api_key.strip() not in message
    assert api_key.replace("Bearer ", "").strip() not in message


def test_run_start_ignores_an_empty_or_test_key() -> None:
    reject_live_stripe_key("")
    reject_live_stripe_key("  ")
    reject_live_stripe_key(SK_TEST)
    reject_live_stripe_key(RK_TEST)


def test_live_read_allows_restricted_live_key_and_rejects_secret_live_key() -> None:
    assert validate_stripe_api_key(RK_LIVE, purpose=KeyPurpose.LIVE_READ) == RK_LIVE
    assert validate_stripe_api_key(SK_TEST, purpose=KeyPurpose.LIVE_READ) == SK_TEST
    assert validate_stripe_api_key(RK_TEST, purpose=KeyPurpose.LIVE_READ) == RK_TEST
    with pytest.raises(StripeKeyError, match="rk_live_"):
        validate_stripe_api_key(SK_LIVE, purpose=KeyPurpose.LIVE_READ)
    with pytest.raises(StripeKeyError, match="not valid"):
        validate_stripe_api_key("pk_live_512345678901234567890abc", purpose=KeyPurpose.LIVE_READ)
