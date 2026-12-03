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

`stripe roundtrip` runs only that check. `run` runs every available check (today that is the same check).

Use a test key (`sk_test_` or `rk_test_`). If the key is `sk_live_` or `rk_live_`, the command exits with a non-zero status and does not call Stripe.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `STRIPE_API_KEY` | — | Test key. Required to create payments. |
| `PAYMENT_CANARY_AMOUNT` | `50` | Amount in the currency's minor unit. Integer from 1 to 2000. |
| `PAYMENT_CANARY_CURRENCY` | `usd` | 3-letter ISO 4217 code, lowercase. |
| `PAYMENT_CANARY_TIMEOUT_SECONDS` | `60` | Maximum time to poll for the event and for `pending_webhooks`. |
| `PAYMENT_CANARY_POLL_INTERVAL_SECONDS` | `2` | Delay between polls. |
| `PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS` | `20` | Timeout for each HTTP request. |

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
