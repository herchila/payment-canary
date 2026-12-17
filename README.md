# payment-canary

[![ci](https://github.com/herchila/payment-canary/actions/workflows/ci.yml/badge.svg)](https://github.com/herchila/payment-canary/actions/workflows/ci.yml)

payment-canary checks that an app applies one test payment once. CI does not call Stripe. The Stripe unit tests mock HTTP. Detail: [docs/stripe.md](docs/stripe.md).

## Stripe

Prefer an `rk_test_` key. A run also accepts `sk_test_`. It rejects `sk_live_` and `rk_live_` before any check. The error names the prefix and does not include the key. Permissions, the webhook, and what each check passes and fails: [docs/stripe.md](docs/stripe.md).

In the Dashboard, test mode, subscribe `WEBHOOK_URL` only to `payment_intent.succeeded`. Use that endpoint's `whsec_` on the app and the canary. `stripe listen` uses a different secret.

### Checks

- `stripe roundtrip` creates and confirms a test PaymentIntent with redirects disabled.
- `stripe replay` waits until `STATE_URL` shows Stripe's delivery, POSTs the event once, and fails unless `applied` is 1. `applied` 2 fails. A different replay URL still POSTs twice.
- `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`. It is ok only when `status` is `succeeded`. It is skipped when `STATE_URL` is empty.
- `stripe failed-deliveries` reads failed or overdue deliveries from the last 24 hours.
- `stripe drift` compares the endpoint `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`.
- `stripe signature-checks` posts one synthetic `payment_intent.succeeded` with a bad signature, with no signature, and with a timestamp 600 seconds old. Each response must be HTTP 4xx. When `STATE_URL` is set, `applied` must stay unchanged. It is skipped when `WEBHOOK_URL` or `STRIPE_WEBHOOK_SECRET` is empty.

In Stripe test mode against the disposable example app (`examples/stripe-app`), not CI: replay was ok at `applied` 1; with `DEDUP_DISABLED=1` replay failed at `applied` 2; `stripe out-of-order` was ok and `STATE_URL` `status` stayed `succeeded`.

### Quick start

In workflows use `uses: herchila/payment-canary@v0`, or pin `@v0.1.0`. See [docs/release-v0.1.0.md](docs/release-v0.1.0.md). From a checkout: `uv sync --locked --all-groups`, then `uv run payment-canary run`.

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

Leave `replay-webhook-url` empty so replay uses `webhook-url`. Env vars and the `STATE_URL` body: [docs/stripe.md](docs/stripe.md). The disposable app and the tunnel: [docs/guide-real-app-stripe.md](docs/guide-real-app-stripe.md).

## Mercado Pago

Mercado Pago is documented in [docs/mercadopago.md](https://github.com/herchila/payment-canary/blob/main/docs/mercadopago.md). The canary signs those webhook POSTs. Mercado Pago does not send them.

## Safety

Use test keys only. Do not put a live provider secret in the workflow. A run rejects `sk_live_` and `rk_live_` before any check. Webhook secrets and `STATE_TOKEN` are sent as headers and are not written to the report.

## More

- [Stripe](docs/stripe.md)
- [Configuration](docs/configuration.md)
- [Credentials](docs/credentials.md)
- [CI and the lab demo](docs/ci.md)
- [Changelog](CHANGELOG.md)
- [Security](SECURITY.md)

MIT. Copyright (c) 2026 Hernán Chilabert.
