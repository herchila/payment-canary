# payment-canary

[![ci](https://github.com/herchila/payment-canary/actions/workflows/ci.yml/badge.svg)](https://github.com/herchila/payment-canary/actions/workflows/ci.yml)

payment-canary checks that an app applies one test payment once. CI does not call Stripe. The Stripe unit tests mock HTTP.

## Stripe

Prefer an `rk_test_` key (limited permissions). A run also accepts `sk_test_`. It rejects `sk_live_` and `rk_live_` before any check. The error names the prefix and does not include the key.

On the API keys page, select Create secret key, then custom permissions. Grant only:

| Resource | Permission |
| --- | --- |
| Payment Intents | Write |
| Events | Read |
| Webhook Endpoints | Read |

Leave Webhook Endpoints Write unset. A full-access choice starts with `sk_test_` and can call every API.

In the Dashboard, test mode, add one webhook endpoint at `WEBHOOK_URL` and subscribe it only to `payment_intent.succeeded`. Use that endpoint's `whsec_` for both the app and the canary. `stripe listen` prints a different secret.

### Checks

Unit tests mock Stripe and prove these. Names and defaults: [docs/configuration.md](docs/configuration.md).

- `stripe roundtrip` creates and confirms a test PaymentIntent with redirect methods disabled.
- `stripe replay` is the duplicate check. When `STATE_URL` is set and the replay URL is `WEBHOOK_URL`, it waits until that endpoint shows Stripe's delivery, POSTs the event once, and fails unless `applied` is 1. `applied` 2 fails. Otherwise it POSTs the event twice and fails when `applied` increases by 2 or more. The lab demo uses the second path.
- `stripe out-of-order` POSTs `payment_intent.succeeded` and then `payment_intent.created`. It is ok only when `STATE_URL` `status` equals `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). It is skipped when `STATE_URL` is empty.
- `stripe failed-deliveries` lists failed or overdue deliveries from the last 24 hours. It only reads.
- `stripe drift` compares the webhook endpoint `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`. It fails when that value is empty or different. It only reads.

CI does not call Stripe. A separate test-mode run against the disposable app had replay ok at `applied` 1 and a failure at `applied` 2 with `DEDUP_DISABLED=1`. `stripe.out_of_order` failed on that run because the app stored the last status. The app now keeps the latest event `created` time and does not leave `succeeded`. That rule is unit-tested and has not been rerun against Stripe. `self-test` does not call Stripe. `check-smoke` expects replay and out-of-order ok (`applied increased by 0`). `check-smoke-dedup-off` expects replay to fail because `applied` increases by 2.

### Quick start

`uses: herchila/payment-canary@v0` needs the floating tag `v0`. That tag is not created yet. See [docs/release-v0.1.0.md](docs/release-v0.1.0.md). Until it exists, from a checkout of this repository: `uv sync --locked --all-groups`, then `uv run payment-canary run`.

```yaml
name: payment-canary
on:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  canary:
    runs-on: ubuntu-latest
    steps:
      - uses: herchila/payment-canary@v0
        with:
          command: run
          stripe-api-key: ${{ secrets.STRIPE_API_KEY }}
          stripe-webhook-secret: ${{ secrets.STRIPE_WEBHOOK_SECRET }}
          webhook-url: ${{ secrets.WEBHOOK_URL }}
          stripe-api-version: "2026-11-18.endive"
          state-url: ${{ secrets.STATE_URL }}
          state-token: ${{ secrets.STATE_TOKEN }}
```

Leave `replay-webhook-url` empty so replay uses `webhook-url`. Those names are the inputs in [`action.yml`](action.yml).

| Variable | Role |
| --- | --- |
| `STRIPE_API_KEY` | `rk_test_` or `sk_test_` |
| `STRIPE_WEBHOOK_SECRET` | Dashboard `whsec_` for `WEBHOOK_URL` |
| `WEBHOOK_URL` | Public URL Stripe calls |
| `STATE_URL` | Snapshot the checks read |
| `STATE_TOKEN` | Optional bearer. Not logged |
| `PAYMENT_CANARY_STRIPE_API_VERSION` | Value drift expects. Drift fails when it is empty |
| `PAYMENT_CANARY_EXPECTED_STATUS` | Out-of-order status. Default `succeeded` |
| `PAYMENT_CANARY_AMOUNT` | Minor units. Default `50` ($0.50 when the currency is `usd`) |

### STATE_URL

One GET. Full rules: [docs/state-endpoint.md](docs/state-endpoint.md).

```text
GET {STATE_URL}?provider=stripe&ref=pi_...
Authorization: Bearer <STATE_TOKEN>
```

```json
{"status": "succeeded", "deliveries": 2, "applied": 1, "updated_at": "2026-12-03T18:00:00Z"}
```

`applied` counts business-effect applications, not status transitions. The disposable app and the tunnel are in [docs/guide-real-app-stripe.md](docs/guide-real-app-stripe.md).

## Mercado Pago

Mercado Pago is documented in [docs/mercadopago.md](https://github.com/herchila/payment-canary/blob/main/docs/mercadopago.md). The canary signs those webhook POSTs. Mercado Pago does not send them.

## Safety

Use test keys only. Do not put a live provider secret in the workflow. A run rejects `sk_live_` and `rk_live_` before any check. Webhook secrets and `STATE_TOKEN` are sent as headers and are not written to the report.

## More

- [Configuration](docs/configuration.md)
- [Credentials](docs/credentials.md)
- [CI and the lab demo](docs/ci.md)
- [Changelog](CHANGELOG.md)
- [Security](SECURITY.md)

MIT. Copyright (c) 2026 Hernán Chilabert.
