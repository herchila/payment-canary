import httpx
import respx

from payment_canary.checks.stripe_roundtrip import StripeRoundtripCheck
from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.runner import run_checks
from payment_canary.stripe_api import MAX_NETWORK_RETRIES, open_stripe_client
from tests.stripe_fixtures import SK_TEST, event, install, webhook_endpoint

WEBHOOK_URL = "https://webhook.test/stripe"
SLACK_URL = "https://hooks.slack.com/services/T000/B000/secret-token"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _settings(**overrides: str) -> Settings:
    env = {
        "STRIPE_API_KEY": SK_TEST,
        "PAYMENT_CANARY_TIMEOUT_SECONDS": "3",
        "PAYMENT_CANARY_POLL_INTERVAL_SECONDS": "1",
        "PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS": "5",
        "WEBHOOK_URL": WEBHOOK_URL,
    }
    env.update(overrides)
    return Settings.from_env(env)


def test_stripe_client_retries_idempotent_calls_twice() -> None:
    client, http_client = open_stripe_client(SK_TEST, 5)
    try:
        assert client._requestor._options.max_network_retries == MAX_NETWORK_RETRIES
        assert MAX_NETWORK_RETRIES == 2
    finally:
        http_client.close()


def test_single_endpoint_still_uses_pending_webhooks() -> None:
    with respx.mock:
        install()
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-one-endpoint",
            webhook_url=WEBHOOK_URL,
        ).run()
        retrieve = [call for call in respx.calls if "/v1/events/evt_" in str(call.request.url)]
    assert result.ok is True
    assert "webhook_deliveries" not in str(retrieve[0].request.url)


def test_other_endpoints_use_delivery_rows_instead_of_pending_count() -> None:
    def _retrieve(request: httpx.Request) -> httpx.Response:
        assert "webhook_deliveries" in str(request.url)
        body = event(pending_webhooks=4)
        body["webhook_deliveries"] = [
            {"webhook_endpoint": "we_receiver", "status": "succeeded"},
            {"webhook_endpoint": "we_other", "status": "pending"},
        ]
        return httpx.Response(200, json=body)

    with respx.mock:
        install(
            retrieve_callback=_retrieve,
            endpoints=[
                webhook_endpoint("we_receiver", url=WEBHOOK_URL),
                webhook_endpoint("we_other", url="https://other.test/hook"),
            ],
        )
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-many",
            webhook_url=WEBHOOK_URL,
        ).run()
    assert result.ok is True
    assert "we_receiver" in result.detail
    assert "delivery succeeded" in result.detail


def test_other_endpoints_fail_when_the_receiver_delivery_failed() -> None:
    def _retrieve(_request: httpx.Request) -> httpx.Response:
        body = event(pending_webhooks=0)
        body["webhook_deliveries"] = [
            {"webhook_endpoint": "we_receiver", "status": "failed"},
        ]
        return httpx.Response(200, json=body)

    with respx.mock:
        install(
            retrieve_callback=_retrieve,
            endpoints=[
                webhook_endpoint("we_receiver", url=WEBHOOK_URL),
                webhook_endpoint("we_other", url="https://other.test/hook"),
            ],
        )
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-failed-row",
            webhook_url=WEBHOOK_URL,
        ).run()
    assert result.ok is False
    assert "we_receiver" in result.detail
    assert "failed" in result.detail


def test_other_endpoints_do_not_pass_on_raw_pending_count_without_rows() -> None:
    def _retrieve(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=event(pending_webhooks=2))

    with respx.mock:
        install(
            retrieve_callback=_retrieve,
            endpoints=[
                webhook_endpoint("we_receiver", url=WEBHOOK_URL),
                webhook_endpoint("we_other", url="https://other.test/hook"),
            ],
        )
        result = StripeRoundtripCheck(
            _settings().stripe,
            clock=FakeClock(),
            run_id="run-no-rows",
            webhook_url=WEBHOOK_URL,
        ).run()
    assert result.ok is False
    assert "webhook_deliveries" in result.detail
    assert "pending_webhooks was not used" in result.detail


def test_slack_summary_is_posted_and_unverified_does_not_fail() -> None:
    output = _Buffer()

    class _Unverified:
        name = "stripe.replay"

        def run(self) -> CheckResult:
            return CheckResult(self.name, False, "idempotency is unverified", 0.1, unverified=True)

    with respx.mock:
        posted = respx.post(SLACK_URL).mock(return_value=httpx.Response(200, text="ok"))
        code = run_checks(
            _settings(),
            checks=[_Unverified()],
            env={"SLACK_WEBHOOK_URL": SLACK_URL},
            stdout=output,
            clock=FakeClock(),
        )
        body = posted.calls[0].request.content.decode()
    assert code == 0
    text = output.getvalue()
    assert "| stripe.replay | unverified |" in text
    assert "| slack | ok |" in text
    assert "1 unverified" in text
    assert "secret-token" not in body
    assert "unverified stripe.replay" in body


def test_slack_http_error_fails_without_logging_the_url() -> None:
    output = _Buffer()

    class _Ok:
        name = "stripe.drift"

        def run(self) -> CheckResult:
            return CheckResult(self.name, True, "versions match", 0.1)

    with respx.mock:
        respx.post(SLACK_URL).mock(return_value=httpx.Response(500))
        code = run_checks(
            _settings(),
            checks=[_Ok()],
            env={"SLACK_WEBHOOK_URL": SLACK_URL},
            stdout=output,
            clock=FakeClock(),
        )
    assert code == 1
    text = output.getvalue()
    assert "HTTP 500" in text
    assert "secret-token" not in text
    assert SLACK_URL not in text


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
