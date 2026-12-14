# Configuration

There is no server and no database. Configuration comes from environment variables. The composite action maps each input to the variable of the same meaning. See [`action.yml`](../action.yml).

Python 3.12 and [uv](https://docs.astral.sh/uv/).

| Variable | Default | Description |
| --- | --- | --- |
| `STRIPE_API_KEY` | — | Test key. Required to create Stripe payments. |
| `PAYMENT_CANARY_AMOUNT` | `50` | Integer from 1 to 2000. Minor units for Stripe (`50` is $0.50 when the currency is `usd`). The same integer is sent as the Mercado Pago order `total_amount` and payment `amount` in the account's major units (`50` is `"50.00"`). |
| `PAYMENT_CANARY_CURRENCY` | `usd` | 3-letter ISO 4217 code for Stripe, lowercase. Mercado Pago uses the currency of the access token's account. |
| `PAYMENT_CANARY_TIMEOUT_SECONDS` | `60` | Maximum time to poll for the Stripe event and for `pending_webhooks`. |
| `PAYMENT_CANARY_POLL_INTERVAL_SECONDS` | `2` | Delay between Stripe polls. |
| `PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS` | `20` | Timeout for each HTTP request, including webhook, Mercado Pago, and state calls. |
| `WEBHOOK_URL` | — | Public http(s) URL Stripe calls. The round trip and the drift check use it. Replay and out-of-order use it when `REPLAY_WEBHOOK_URL` is empty. |
| `REPLAY_WEBHOOK_URL` | `WEBHOOK_URL` | Optional http(s) URL for `stripe replay` and `stripe out-of-order` only. |
| `STRIPE_WEBHOOK_SECRET` | — | Stripe webhook signing secret (`whsec_...`). Required together with `WEBHOOK_URL` for replay. |
| `STATE_URL` | — | Optional. Shared by Stripe and Mercado Pago. See [the contract](state-endpoint.md). |
| `STATE_TOKEN` | — | Optional bearer token for `STATE_URL`. Sent as `Authorization` and never logged. |
| `PAYMENT_CANARY_EVENT_ID` | — | Optional Stripe event to replay instead of the one from the round trip. |
| `PAYMENT_CANARY_PAYMENT_INTENT_ID` | — | Optional PaymentIntent for the out-of-order check. |
| `PAYMENT_CANARY_EXPECTED_STATUS` | `succeeded` | Status out-of-order expects from `STATE_URL`. The check is ok only when `status` equals this value. |
| `PAYMENT_CANARY_STRIPE_API_VERSION` | — | API version the drift check expects on the webhook endpoint. |
| `SLACK_WEBHOOK_URL` | — | Optional https Slack incoming webhook. A short summary is posted. The URL is not logged. |
| `MP_ACCESS_TOKEN` | — | Mercado Pago access token. When unset, `run` does not include Mercado Pago checks. Creating a payment accepts `TEST-`, or `APP_USR-` only after `GET /users/me` reports `test_user`. |
| `MP_WEBHOOK_URL` | — | http(s) URL that receives the signed Mercado Pago notification. Required by `mp replay`. |
| `MP_WEBHOOK_SECRET` | — | Secret Mercado Pago shows for the webhook. Required by `mp replay`. It is not logged. |
| `MP_PAYMENT_ID` | — | Optional. With `MP_EXTERNAL_REFERENCE`, `mp replay` signs that payment and does not create one. |
| `MP_EXTERNAL_REFERENCE` | — | Optional pair to `MP_PAYMENT_ID`. This is the `STATE_URL` ref. |

## Commands

`run` always runs the Stripe checks. It runs the three Mercado Pago checks only when `MP_ACCESS_TOKEN` is set.

Stripe:

- `stripe roundtrip` creates and confirms a test PaymentIntent.
- `stripe replay` signs an event and POSTs it twice.
- `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`.
- `stripe failed-deliveries` lists the last 24 hours of events whose delivery failed or is still pending past the timeout.
- `stripe drift` compares a webhook endpoint's `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`.

`self-test` does not call Stripe. It signs one synthetic `succeeded` event, posts it once, then runs replay (the same event, twice) and the out-of-order pair against `REPLAY_WEBHOOK_URL`. That first POST does not follow redirects. A 3xx response fails the command, the same way any other non-2xx webhook POST fails. With dedup, replay is ok because the handler does not apply the succeeded effect again, so `applied` does not increase. With dedup off, each replay post applies that effect again, `status` stays `succeeded`, `applied` increases by 2, and the check fails. Out-of-order requires status `succeeded`. `STRIPE_API_KEY` is not used. The composite action still requires the `stripe-api-key` input. Mercado Pago verdicts are unit-tested with mocks only.

The action accepts `run` and `self-test` only. The individual `stripe` and `mp` commands are for the CLI.

## Output

Every run writes a plain-text report to stdout. Each line shows the check name, a status (`ok`, `fail`, `skipped`, or `unverified`), a one-line reason, and an `error:` line when the status is `fail`.

When `GITHUB_STEP_SUMMARY` is set, the markdown table is appended to that file as well. If `SLACK_WEBHOOK_URL` is set, a short summary is posted there. Configuration errors use the same plain-text format before a non-zero exit. Secrets, signatures, and the Slack URL are not written into the report.

Stripe reads, and the PaymentIntent create and confirm calls (those send idempotency keys), use `max_network_retries=2`. Mercado Pago requests use the HTTP timeout and do not retry a create; the idempotency key is there so a manual retry of the same request does not create a second charge.

## Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Tests do not use the network. Stripe and Mercado Pago HTTP calls are mocked. No real credentials are required.
