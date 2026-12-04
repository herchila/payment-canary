# payment-canary

Payment canary for CI. It creates a Stripe test PaymentIntent and, when Mercado Pago is configured, an approved Mercado Pago test payment. It replays the signed webhook, checks that the receiver recorded the payment once, and reports failed Stripe deliveries and webhook API-version drift.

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

Stripe commands:

- `stripe roundtrip` creates and confirms a test PaymentIntent.
- `stripe replay` signs an event and POSTs it twice.
- `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`.
- `stripe failed-deliveries` lists the last 24 hours of events whose delivery failed or is still pending past the timeout.
- `stripe drift` compares a webhook endpoint's `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`.

Mercado Pago commands, using a `TEST-` access token:

```bash
export MP_ACCESS_TOKEN=TEST-replace-me
export MP_WEBHOOK_URL=https://example.test/mercadopago
export MP_WEBHOOK_SECRET=replace-me
export STATE_URL=https://example.test/state
uv run payment-canary mp roundtrip
uv run payment-canary mp replay
uv run payment-canary mp reconcile
```

- `mp roundtrip` creates one approved test payment with a unique `external_reference`.
- `mp replay` builds a payment notification, signs it, and POSTs that same notification twice.
- `mp reconcile` searches payments created in the last 24 hours and compares each `external_reference` with `STATE_URL`.

`run` always runs the Stripe checks. It runs the three Mercado Pago checks only when `MP_ACCESS_TOKEN` is set. An empty token leaves them out of the report.

`self-test` does not call Stripe. It signs synthetic events, posts the replay event twice and the out-of-order pair to `REPLAY_WEBHOOK_URL`, and requires `STATE_URL` to report count 1 and status `succeeded`. `STRIPE_API_KEY` is not used.

Use a Stripe test key (`sk_test_` or `rk_test_`) for anything that creates a Stripe payment. `sk_live_` and `rk_live_` are rejected before that call. `stripe failed-deliveries` and `stripe drift` only read: they accept `rk_live_`, `rk_test_`, and `sk_test_`, and still reject `sk_live_`.

Mercado Pago payment creation accepts only an access token that starts with `TEST-`. See the credential limitation below.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `STRIPE_API_KEY` | — | Test key. Required to create Stripe payments. |
| `PAYMENT_CANARY_AMOUNT` | `50` | Integer from 1 to 2000. Minor units for Stripe (`50` is $0.50 when the currency is `usd`). The same integer is sent as Mercado Pago `transaction_amount` in the account's major units (`50` is 50 of that currency). |
| `PAYMENT_CANARY_CURRENCY` | `usd` | 3-letter ISO 4217 code for Stripe, lowercase. Mercado Pago uses the currency of the access token's account. |
| `PAYMENT_CANARY_TIMEOUT_SECONDS` | `60` | Maximum time to poll for the Stripe event and for `pending_webhooks`. |
| `PAYMENT_CANARY_POLL_INTERVAL_SECONDS` | `2` | Delay between Stripe polls. |
| `PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS` | `20` | Timeout for each HTTP request, including webhook, Mercado Pago, and state calls. |
| `WEBHOOK_URL` | — | Public http(s) URL Stripe calls. The round trip and the drift check use it. Replay and out-of-order use it when `REPLAY_WEBHOOK_URL` is empty. |
| `REPLAY_WEBHOOK_URL` | `WEBHOOK_URL` | Optional http(s) URL for `stripe replay` and `stripe out-of-order` only. |
| `STRIPE_WEBHOOK_SECRET` | — | Stripe webhook signing secret (`whsec_...`). Required together with `WEBHOOK_URL`. |
| `STATE_URL` | — | Optional. Shared by Stripe and Mercado Pago. See [the contract](docs/state-endpoint.md). |
| `STATE_TOKEN` | — | Optional bearer token for `STATE_URL`. Sent as `Authorization` and never logged. |
| `PAYMENT_CANARY_EVENT_ID` | — | Optional Stripe event to replay instead of the one from the round trip. |
| `PAYMENT_CANARY_PAYMENT_INTENT_ID` | — | Optional PaymentIntent for the out-of-order check. |
| `PAYMENT_CANARY_EXPECTED_STATUS` | `succeeded` | Status out-of-order expects from `STATE_URL`. |
| `PAYMENT_CANARY_STRIPE_API_VERSION` | — | API version the drift check expects on the webhook endpoint. |
| `SLACK_WEBHOOK_URL` | — | Optional https Slack incoming webhook. A short summary is posted. The URL is not logged. |
| `MP_ACCESS_TOKEN` | — | Mercado Pago access token. When unset, `run` does not include Mercado Pago checks. Creating a payment requires a `TEST-` token. |
| `MP_WEBHOOK_URL` | — | http(s) URL that receives the signed Mercado Pago notification. Required by `mp replay`. |
| `MP_WEBHOOK_SECRET` | — | Secret Mercado Pago shows for the webhook. Required by `mp replay`. It is not logged. |
| `MP_PAYMENT_ID` | — | Optional. With `MP_EXTERNAL_REFERENCE`, `mp replay` signs that payment and does not create one. |
| `MP_EXTERNAL_REFERENCE` | — | Optional pair to `MP_PAYMENT_ID`. This is the `STATE_URL` ref. |

## Statuses

The report table uses four statuses:

| Status | Meaning |
| --- | --- |
| `ok` | Pass. The check finished and the assertion held. |
| `fail` | The check ran and the assertion did not hold, or the configuration for that check was rejected. |
| `skipped` | The check did not call the provider because a required optional input was absent. Out-of-order and `mp reconcile` skip when `STATE_URL` is unset. |
| `unverified` | The webhook accepted both deliveries, but `STATE_URL` is unset, so idempotency was not checked. This is not a pass. |

The process exits non-zero when any row is `fail`, the Slack post fails, or the report cannot be written. `skipped` and `unverified` are shown and do not by themselves change the exit code. The summary line counts them only when they are non-zero.

## STATE_URL

The full request, response, and a copyable endpoint are in [docs/state-endpoint.md](docs/state-endpoint.md).

One http(s) GET serves both providers. The canary adds `provider` and `ref`. It does not send `run_id`. When `STATE_TOKEN` is set, the request includes `Authorization: Bearer <token>`. The token is not logged. The response the checks require is:

```json
{"status": "succeeded", "count": 1}
```

`status` is the latest stored state for that ref. `count` is how many times the ref was recorded. A bool is not a valid `count`. `event_ids` and `updated_at` may be present; the canary ignores them.

Stripe queries `provider=stripe` and `ref` equal to the PaymentIntent id (`pi_...`). Replay requires `count` 1. Out-of-order requires `status` to equal `PAYMENT_CANARY_EXPECTED_STATUS`. Without `STATE_URL`, replay still requires both webhook responses to be 2xx and is `unverified`. Out-of-order is `skipped` and does not send events.

Mercado Pago queries `provider=mercadopago` and `ref` equal to the payment's `external_reference` (the value this canary generates, shaped `payment-canary-<hex>`). That is not the Mercado Pago payment id. The notification's `data.id` is the payment id, and the signature covers that id. Replay requires `count` 1. Reconcile loads every payment returned for the last 24 hours and requires `count` greater than 0 and `status` equal to the payment's Mercado Pago `status` (for a round-trip payment, `approved`). A non-2xx response, `count` 0, or a different status fails the check. Without `STATE_URL`, replay is `unverified` and reconcile is `skipped`.

## Mercado Pago webhook signature

`mp replay` POSTs the same JSON body twice to `MP_WEBHOOK_URL` with the same headers:

- `x-request-id`: one id for both deliveries
- `x-signature`: `ts=<unix seconds>,v1=<hex hmac-sha256>`
- query `data.id`: the payment id

The HMAC key is `MP_WEBHOOK_SECRET`. The signed manifest, without a trailing newline, is:

```text
id:<data.id>;request-id:<x-request-id>;ts:<ts>;
```

If `data.id` contains letters, it is lowercased in the manifest, the query string, and the JSON body. A numeric id is left unchanged. Both responses must be 2xx. Redirects are not followed.

The round trip creates the payment with Mercado Pago's published test card and cardholder name `APRO`, which the test environment approves. Card-token and payment requests send `X-Idempotency-Key`. The payment is created only after the token is accepted as `TEST-`. If the response says `live_mode` true, the check fails.

## Credential limitation

Mercado Pago's Checkout API credentials page says the test access token for those integrations starts with `APP_USR`. Production credentials use the same prefix, so a string that starts with `APP_USR-` might be a test token or a production token. The Payments API documents a separate `TEST-` access token that is valid for test charges.

This canary will not create a payment unless the token starts with `TEST-`. `APP_USR-` is rejected before `POST /v1/card_tokens` and `POST /v1/payments`. There is no call that can prove an `APP_USR-` token is a test token without risking a real charge, so those tokens cannot run `mp roundtrip`.

`mp reconcile`, and `mp replay` when both `MP_PAYMENT_ID` and `MP_EXTERNAL_REFERENCE` are already set, accept `TEST-` or `APP_USR-` because they do not create a payment. Search still fails if any returned payment has `live_mode` true. An empty 24-hour window does not prove the token is a test token. Do not point `MP_PAYMENT_ID` at a production payment: that replay path does not ask Mercado Pago whether the id is live.

## Webhook delivery count

`pending_webhooks` counts every endpoint on the Stripe account, including Connect or app endpoints that do not appear when you list webhook endpoints. Run the canary on a test account whose only endpoint is the receiver.

If `WEBHOOK_URL` matches exactly one enabled endpoint and another enabled endpoint exists, the round trip does not treat `pending_webhooks == 0` as success. It reads `webhook_deliveries` on the event (requested with `expand[]=webhook_deliveries`). Each row has `webhook_endpoint` and `status` (`succeeded`, `pending`, or `failed`). Success is that endpoint's status `succeeded`, even when other endpoints are still pending. If those rows are absent, the check fails instead of guessing from the account-wide count. Stripe's documented Event object does not include per-endpoint delivery rows; Workbench shows them. The canary reads the rows when the API returns them.

Use one test account per provider, with a single webhook endpoint aimed at the URL the canary calls. A second enabled endpoint makes the Stripe account-wide pending count ambiguous, and extra Mercado Pago payments in the last 24 hours are part of reconcile.

## GitHub Action

`action.yml` is a composite action. Check out this repository, then use `./`.

The repository workflow `.github/workflows/payment-canary.yml` runs on `workflow_dispatch` only. The `canary` job uses GitHub Environment **`sandbox`**, so `STRIPE_API_KEY`, `STRIPE_WEBHOOK_SECRET`, and `WEBHOOK_URL` must be configured on that environment. Optional secrets on the same environment include `STATE_TOKEN`, `SLACK_WEBHOOK_URL`, and the Mercado Pago pairings.

That workflow starts `examples/receiver` on `127.0.0.1:8765` through `.github/actions/start-receiver` and points `REPLAY_WEBHOOK_URL` and `STATE_URL` at it. The round trip still uses the public `WEBHOOK_URL`, because Stripe has to reach that host. Replay posts the round-trip event to the local receiver twice, so `count` stays 1. Out-of-order posts there too and reads the final status. No extra secret is required. If `STATE_TOKEN` is set on `sandbox`, the receiver and the canary both use it. `STATE_URL` from the environment is not used by this workflow. If the job does not succeed, `.github/actions/receiver-log` prints the receiver log without the webhook secret.

CI (`.github/workflows/ci.yml`) runs on every pull request and every push, including `main`. The jobs are `check` (ruff and pytest), `check-actionlint` (shellcheck 0.12.0 and actionlint 1.7.12 on every workflow, including `examples/workflows`), and `check-smoke`. `check-smoke` uses the same `start-receiver` action as the manual workflow, then runs the composite action with `command: self-test` and a dummy `whsec_` secret. It asserts `stripe.replay` and `stripe.out_of_order` pass. It does not use GitHub secrets and does not call Stripe, so it does not cover the round trip, failed deliveries, drift, or Mercado Pago. Mark `check`, `check-actionlint`, and `check-smoke` as required status checks if those jobs should block a merge. This repository does not change branch protection.

`examples/workflows/payment-canary.yml` is a separate example with a 30-minute schedule (`*/30 * * * *`) that passes repository secrets as inputs. CI lints that file and does not run it.

`stripe-api-key` is required by the composite action. `mp-access-token`, `mp-webhook-secret`, and `mp-webhook-url` are optional and default to empty. Mercado Pago checks run only when `mp-access-token` is non-empty. Leave those secrets unset to run Stripe only.

## Output

Every run writes a plain-text report to stdout. Each line shows the check name, a status (`pass`, `fail`, `skipped`, or `unverified`), a one-line reason, and an `error:` line when the status is `fail`. That text appears in GitHub Actions job logs even when a step summary is configured.

When `GITHUB_STEP_SUMMARY` is set, the markdown table is appended to that file as well. If `SLACK_WEBHOOK_URL` is set, a short summary is posted there. Configuration errors emit the same plain-text format to stdout before a non-zero exit. Secrets, signatures, and the Slack URL are not written into the report.

Stripe reads, and the PaymentIntent create and confirm calls (those send idempotency keys), use `max_network_retries=2`. Mercado Pago requests use the HTTP timeout and do not retry a create; the idempotency key is there so a manual retry of the same request does not create a second charge.

## Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Tests do not use the network. Stripe and Mercado Pago HTTP calls are mocked with respx. No real credentials are required.

## License

MIT. Copyright (c) 2026 Hernán Chilabert.
