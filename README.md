# payment-canary

Payment canary for CI. This version runs a Stripe test-mode round trip: it creates and confirms a PaymentIntent with `pm_card_visa`, finds the `payment_intent.succeeded` event, and waits until `pending_webhooks` is 0.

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

`stripe roundtrip` runs only that check. `stripe replay` signs an event and POSTs it twice. `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`. `run` runs every available check.

Use a test key (`sk_test_` or `rk_test_`) for anything that creates a payment. If the key is `sk_live_` or `rk_live_`, that command exits with a non-zero status and does not call Stripe.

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

### STATE_URL

`GET {STATE_URL}?provider=stripe&ref={payment_intent_id}` returns JSON:

```json
{"status": "succeeded", "count": 1}
```

`status` is the latest stored state for that ref. `count` is how many times the ref was recorded. Replay requires `count` 1. Out-of-order requires `status` to equal `PAYMENT_CANARY_EXPECTED_STATUS`. The URL must be http or https. Without `STATE_URL`, replay still checks that both webhook responses are 2xx and says idempotency was not checked. Out-of-order is reported as skipped and does not send events.

## Output

If `GITHUB_STEP_SUMMARY` is set, the markdown report is appended to that file. Otherwise it is printed to stdout. The process exits with a non-zero status when any check fails or the report cannot be written.

## Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Tests do not use the network: they mock the Stripe API with respx.

## License

MIT. Copyright (c) 2026 Hernán Chilabert.
