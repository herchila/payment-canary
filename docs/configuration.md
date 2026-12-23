# Configuration

There is no server and no database. Configuration comes from environment variables. The composite action maps each input to the variable of the same meaning. See [`action.yml`](../action.yml).

Python 3.12 and [uv](https://docs.astral.sh/uv/).

| Variable | Default | Description |
| --- | --- | --- |
| `STRIPE_API_KEY` | — | Test key (`sk_test_` or `rk_test_`). Required when Stripe checks run. Leave it empty and set `MP_ACCESS_TOKEN` to run Mercado Pago only. |
| `PAYMENT_CANARY_AMOUNT` | `50` | Integer from 1 to 2000. Minor units for Stripe only (`50` is $0.50 when the currency is `usd`). |
| `PAYMENT_CANARY_MP_AMOUNT` | `50` | Integer from 1 to 2000. Major units of the Mercado Pago account currency, sent as `"50.00"` on the order. Independent of `PAYMENT_CANARY_AMOUNT`. The minimum accepted depends on the account and currency. On the 2026-12-14 sandbox run, `1` was rejected (`invalid_transaction_amount`) and `5`, `10`, and `50` ARS were accepted. |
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
| `PAYMENT_CANARY_PAYMENT_INTENT_ID` | — | Optional PaymentIntent for the out-of-order check. In offline mode this is the out-of-order payment; seed it in a fresh state. |
| `PAYMENT_CANARY_OFFLINE` | off | Set to `1` to run `payment-canary run` offline. `0` or empty keeps the default. Any other value fails. `--offline` enables offline even when this is `0`. |
| `PAYMENT_CANARY_REPLAY_PAYMENT_INTENT_ID` | generated | Offline sequential replay payment. Seed it in a fresh state when the app ignores unknown payments. Must differ from the other offline payment ids. |
| `PAYMENT_CANARY_CONCURRENT_REPLAY_PAYMENT_INTENT_ID` | generated | Offline concurrent-replay payment. Same seeding rule. Must differ from the other offline payment ids. |
| `PAYMENT_CANARY_EXPECTED_STATUS` | `succeeded` | Status out-of-order expects from `STATE_URL`. The check is ok only when `status` equals this value. |
| `PAYMENT_CANARY_STRIPE_API_VERSION` | — | API version the drift check expects on the webhook endpoint. |
| `SLACK_WEBHOOK_URL` | — | Optional https Slack incoming webhook. A short summary is posted. The URL is not logged. |
| `MP_ACCESS_TOKEN` | — | Mercado Pago access token. When unset, `run` does not include Mercado Pago checks. Creating a payment accepts `TEST-`, or `APP_USR-` only after `GET /users/me` reports `test_user`. |
| `MP_WEBHOOK_URL` | — | http(s) URL that receives the signed Mercado Pago notification. Required by `mp replay`. |
| `MP_WEBHOOK_SECRET` | — | Secret Mercado Pago shows for the webhook. Required by `mp replay`. It is not logged. |
| `MP_PAYMENT_ID` | — | Optional. With `MP_EXTERNAL_REFERENCE`, `mp replay` signs that payment and does not create one. |
| `MP_EXTERNAL_REFERENCE` | — | Optional pair to `MP_PAYMENT_ID`. This is the `STATE_URL` ref. |

## Commands

`run` runs the Stripe checks when `STRIPE_API_KEY` is set. It also runs them when that key is empty and `MP_ACCESS_TOKEN` is empty, and those checks fail before any provider call. It runs the three Mercado Pago checks only when `MP_ACCESS_TOKEN` is set. An empty Stripe key with a Mercado Pago token runs Mercado Pago only.

Stripe:

- `stripe roundtrip` creates and confirms a test PaymentIntent.
- `stripe replay` signs an event. When `STATE_URL` is set and the replay URL is `WEBHOOK_URL`, it waits until `STATE_URL` shows Stripe's delivery, POSTs once, and fails unless `applied` is 1. Otherwise it POSTs twice. The lab demo sets a different replay URL, so it POSTs twice.
- `stripe concurrent-replay` posts one signed event 3 times at once. `run` does this after the round trip and before sequential replay.
- `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`.
- `stripe failed-deliveries` lists the last 24 hours of events whose delivery failed or is still pending past the timeout.
- `stripe drift` compares a webhook endpoint's `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`.
- `stripe signature-checks` posts a synthetic event with a bad signature, no signature, and a 600-second-old timestamp. Each response must be HTTP 4xx.

`run --offline` (or `PAYMENT_CANARY_OFFLINE=1`) does not call Stripe or Mercado Pago. It reuses replay, concurrent replay, out-of-order, and signature checks with locally signed synthetic events. Round trip, failed deliveries, and drift are reported as not tested. Default payment ids and event ids are unique per run. Configure the three payment-id variables when the app must already know the payment, and keep those payments seeded and fresh. Offline does not prove that Stripe can reach the webhook, that the endpoint secret matches the Dashboard, or that real Stripe payloads are handled. Without `STATE_URL`, replay and concurrent replay stay unverified. The composite action reads `PAYMENT_CANARY_OFFLINE` from the caller environment.

`self-test` does not call Stripe. It signs one synthetic `succeeded` event, posts it once, then runs replay (the same event, twice) and the out-of-order pair against `REPLAY_WEBHOOK_URL`. That first POST does not follow redirects. A 3xx response fails the command, the same way any other non-2xx webhook POST fails. With dedup, replay is ok because the handler does not apply the succeeded effect again, so `applied` does not increase. With dedup off, each replay post applies that effect again, `status` stays `succeeded`, `applied` increases by 2, and the check fails. Out-of-order requires status `succeeded`. `STRIPE_API_KEY` is not used. The `stripe-api-key` action input is optional for `self-test` and for a Mercado Pago-only `run`. Step-by-step local run with the lab receiver and no Stripe account: [README](../README.md#try-without-stripe-self-test). Mercado Pago checks are unit-tested with mocks. On 2026-12-14, locally, against a real app with Mercado Pago sandbox, `mp roundtrip`, `mp replay`, and `mp reconcile` were ok, and replay failed when the app applied the same payment twice. The webhook was delivered by the canary's signed POST, not by Mercado Pago. Applied was counted in the app's canary recorder, not fulfillment (unverified).

The action accepts `run` and `self-test` only. The individual `stripe` and `mp` commands are for the CLI.

## Output

Every run writes a plain-text report to stdout. Each line shows the check name, a status (`ok`, `fail`, `skipped`, or `unverified`), a one-line reason, and an `error:` line when the status is `fail`. The summary line is `N ok, N fail, N not tested`. Not tested is `skipped` plus `unverified`. When either of those is non-zero, the summary lists them in parentheses. They do not change the exit code.

When `GITHUB_STEP_SUMMARY` is set, the markdown table is appended to that file as well. If `SLACK_WEBHOOK_URL` is set, a short summary is posted there. Configuration errors use the same plain-text format before a non-zero exit. Secrets, signatures, and the Slack URL are not written into the report.

Stripe reads, and the PaymentIntent create and confirm calls (those send idempotency keys), use `max_network_retries=2`. Mercado Pago creates use the HTTP timeout and are not retried; the idempotency key is there so a manual retry of the same request does not create a second charge. After the order is processed, `GET /v1/payments/search` is retried for up to 10 seconds while it returns no payment, because that search is eventually consistent. The numeric `results[].id` is what `mp replay` signs. The Orders transaction id is not.

## Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Tests do not use the network. Stripe and Mercado Pago HTTP calls are mocked. No real credentials are required.
