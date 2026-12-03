# payment-canary

Payment canary for CI. It creates a test PaymentIntent, replays and reorders the signed webhook, and checks recent failed deliveries and webhook API-version drift.

There is no server and no database. Configuration comes from environment variables.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)

## Local use

```bash
uv sync --locked --all-groups
export STRIPE_API_KEY=sk_test_replace_me
uv run payment-canary stripe roundtrip
uv run payment-canary run
```

`stripe roundtrip` creates and confirms a test PaymentIntent. `stripe replay` signs an event and POSTs it twice. `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`. `stripe failed-deliveries` lists the last 24 hours of events whose delivery failed or is still pending past the timeout. `stripe drift` compares a webhook endpoint's `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`. `run` runs every check.

Use a test key (`sk_test_` or `rk_test_`) for anything that creates a payment. `sk_live_` and `rk_live_` are rejected before that call. `stripe failed-deliveries` and `stripe drift` only read: they accept `rk_live_`, `rk_test_`, and `sk_test_`, and still reject `sk_live_`.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `STRIPE_API_KEY` | — | Test key. Required to create payments. |
| `PAYMENT_CANARY_AMOUNT` | `50` | Amount in the currency's minor unit. Integer from 1 to 2000. |
| `PAYMENT_CANARY_CURRENCY` | `usd` | 3-letter ISO 4217 code, lowercase. |
| `PAYMENT_CANARY_TIMEOUT_SECONDS` | `60` | Maximum time to poll for the event and for `pending_webhooks`. |
| `PAYMENT_CANARY_POLL_INTERVAL_SECONDS` | `2` | Delay between polls. |
| `PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS` | `20` | Timeout for each HTTP request, including webhook and state calls. |
| `WEBHOOK_URL` | — | http(s) URL that receives signed events. Required by replay and by out-of-order when state is checked. |
| `STRIPE_WEBHOOK_SECRET` | — | Webhook signing secret (`whsec_...`). Required together with `WEBHOOK_URL`. |
| `STATE_URL` | — | Optional. When set, replay checks idempotency and out-of-order checks the final status. |
| `PAYMENT_CANARY_EVENT_ID` | — | Optional event to replay instead of the one from the round trip. |
| `PAYMENT_CANARY_PAYMENT_INTENT_ID` | — | Optional PaymentIntent for the out-of-order check. |
| `PAYMENT_CANARY_EXPECTED_STATUS` | `succeeded` | Status out-of-order expects from `STATE_URL`. |
| `PAYMENT_CANARY_STRIPE_API_VERSION` | — | API version the drift check expects on the webhook endpoint. |
| `SLACK_WEBHOOK_URL` | — | Optional https Slack incoming webhook. A short summary is posted. The URL is not logged. |

### STATE_URL

`GET {STATE_URL}?provider=stripe&ref={payment_intent_id}` returns JSON:

```json
{"status": "succeeded", "count": 1}
```

`status` is the latest stored state for that ref. `count` is how many times the ref was recorded. Replay requires `count` 1. Out-of-order requires `status` to equal `PAYMENT_CANARY_EXPECTED_STATUS`. The URL must be http or https. Without `STATE_URL`, replay still requires both webhook responses to be 2xx and is reported as `unverified` (not a pass and not a failure). Out-of-order is reported as skipped and does not send events. Skipped and unverified results do not by themselves make the process exit non-zero.

### Webhook delivery count

`pending_webhooks` counts every endpoint on the account, including Connect or app endpoints that do not appear when you list webhook endpoints. Run the canary on a test account whose only endpoint is the receiver.

If `WEBHOOK_URL` matches exactly one enabled endpoint and another enabled endpoint exists, the round trip does not treat `pending_webhooks == 0` as success. It reads `webhook_deliveries` on the event (requested with `expand[]=webhook_deliveries`). Each row has `webhook_endpoint` and `status` (`succeeded`, `pending`, or `failed`). Success is that endpoint's status `succeeded`, even when other endpoints are still pending. If those rows are absent, the check fails instead of guessing from the account-wide count. Stripe's documented Event object does not include per-endpoint delivery rows; Workbench shows them. The canary reads the rows when the API returns them.

### GitHub Action

`action.yml` is a composite action. `examples/workflows/payment-canary.yml` runs it every 30 minutes and passes secrets as inputs. Check out this repository, then use `./`.

## Output

If `GITHUB_STEP_SUMMARY` is set, the markdown report is appended to that file. Otherwise it is printed to stdout. If `SLACK_WEBHOOK_URL` is set, a short summary is posted there. The process exits with a non-zero status when any check fails, the Slack post fails, or the report cannot be written. Skipped and unverified rows are shown and do not fail the process.

Stripe reads, and the PaymentIntent create and confirm calls (those send idempotency keys), use `max_network_retries=2`.

## Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Tests do not use the network: they mock the Stripe API with respx.

## License

MIT. Copyright (c) 2026 Hernán Chilabert.
