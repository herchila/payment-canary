import pytest

from payment_canary.config import (
    DEFAULT_AMOUNT,
    DEFAULT_CURRENCY,
    DEFAULT_MP_AMOUNT,
    MAX_AMOUNT,
    ConfigError,
    Settings,
)


def test_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.stripe.api_key == ""
    assert settings.stripe.amount == DEFAULT_AMOUNT
    assert settings.stripe.currency == DEFAULT_CURRENCY
    assert settings.stripe.timeout_seconds == 60
    assert settings.stripe.poll_interval_seconds == 2
    assert settings.stripe.http_timeout_seconds == 20
    assert settings.webhook.url == ""
    assert settings.webhook.replay_url == ""
    assert settings.webhook.secret == ""
    assert settings.webhook.state_url == ""
    assert settings.webhook.state_token == ""
    assert settings.webhook.expected_status == "succeeded"
    assert settings.stripe.api_version == ""
    assert settings.slack_webhook_url == ""
    assert settings.mp.access_token == ""
    assert settings.mp.webhook_secret == ""
    assert settings.mp.webhook_url == ""
    assert settings.mp.enabled is False
    assert settings.mp.amount == DEFAULT_MP_AMOUNT
    assert settings.offline is False
    assert settings.webhook.replay_payment_intent_id == ""
    assert settings.webhook.concurrent_replay_payment_intent_id == ""


def test_overrides() -> None:
    settings = Settings.from_env(
        {
            "STRIPE_API_KEY": "sk_test_512345678901234567890abc",
            "PAYMENT_CANARY_AMOUNT": "75",
            "PAYMENT_CANARY_CURRENCY": "EUR",
            "PAYMENT_CANARY_TIMEOUT_SECONDS": "12.5",
            "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "0.5",
            "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "8",
        }
    )
    assert settings.stripe.amount == 75
    assert settings.stripe.currency == "eur"
    assert settings.stripe.timeout_seconds == 12.5
    assert settings.webhook.replay_url == ""
    assert settings.stripe.poll_interval_seconds == 0.5
    assert settings.stripe.http_timeout_seconds == 8


def test_replay_url_defaults_to_webhook_url_and_can_be_overridden() -> None:
    inherited = Settings.from_env({"WEBHOOK_URL": "https://public.test/stripe"})
    assert inherited.webhook.replay_url == "https://public.test/stripe"
    assert inherited.webhook.replay_url_name() == "WEBHOOK_URL"
    separate = Settings.from_env(
        {
            "WEBHOOK_URL": "https://public.test/stripe",
            "REPLAY_WEBHOOK_URL": "http://127.0.0.1:8765/stripe/webhook",
        }
    )
    assert separate.webhook.url == "https://public.test/stripe"
    assert separate.webhook.replay_url == "http://127.0.0.1:8765/stripe/webhook"
    assert separate.webhook.replay_url_name() == "REPLAY_WEBHOOK_URL"


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({"PAYMENT_CANARY_AMOUNT": "no"}, "integer"),
        ({"PAYMENT_CANARY_AMOUNT": "0"}, str(MAX_AMOUNT)),
        ({"PAYMENT_CANARY_AMOUNT": "2001"}, str(MAX_AMOUNT)),
        ({"PAYMENT_CANARY_MP_AMOUNT": "no"}, "PAYMENT_CANARY_MP_AMOUNT"),
        ({"PAYMENT_CANARY_MP_AMOUNT": "0"}, "major units"),
        ({"PAYMENT_CANARY_CURRENCY": "us"}, "3-letter"),
        ({"PAYMENT_CANARY_TIMEOUT_SECONDS": "-1"}, "greater than 0"),
        ({"PAYMENT_CANARY_TIMEOUT_SECONDS": "inf"}, "greater than 0"),
        ({"PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "0"}, "greater than 0"),
        ({"PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "999"}, "at most"),
        ({"PAYMENT_CANARY_EXPECTED_STATUS": "not a token"}, "single token"),
        ({"PAYMENT_CANARY_OFFLINE": "yes"}, "PAYMENT_CANARY_OFFLINE must be 1 or 0"),
        ({"PAYMENT_CANARY_OFFLINE": "true"}, "PAYMENT_CANARY_OFFLINE must be 1 or 0"),
    ],
)
def test_invalid_values(env: dict[str, str], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        Settings.from_env(env)


def test_offline_env_accepts_only_1_and_0() -> None:
    assert Settings.from_env({"PAYMENT_CANARY_OFFLINE": "1"}).offline is True
    assert Settings.from_env({"PAYMENT_CANARY_OFFLINE": "0"}).offline is False
    assert Settings.from_env({"PAYMENT_CANARY_OFFLINE": " 1 "}).offline is True
