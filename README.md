# payment-canary

[![ci](https://github.com/herchila/payment-canary/actions/workflows/ci.yml/badge.svg)](https://github.com/herchila/payment-canary/actions/workflows/ci.yml)

payment-canary checks that an app applies one test payment once. CI does not call Stripe. The Stripe unit tests mock HTTP. Detail: [docs/stripe.md](docs/stripe.md).

## Try without Stripe (`self-test`)

No Stripe account and no `STRIPE_API_KEY` are required. From a checkout, `uv run payment-canary self-test` signs synthetic `payment_intent` events and runs `stripe.replay` and `stripe.out-of-order` against the lab receiver in [`examples/receiver`](examples/receiver/app.py). That is the same local path CI exercises in `check-smoke`. The command does not call Stripe.

**What it shows:** webhook signing with your `whsec_`, replay and `STATE_URL` wiring against the lab receiver, and replay idempotency when the receiver dedups (the report should include `applied increased by 0`).

**What it does not show:** Stripe test-mode delivery to your public `WEBHOOK_URL`, or the round trip, failed deliveries, or drift checks. Those need Stripe test credentials and the [Quick start](#quick-start) flow (or [docs/guide-real-app-stripe.md](docs/guide-real-app-stripe.md)). The differentiator is the real-app `stripe.replay` path: when the replay URL is `WEBHOOK_URL`, the canary waits for Stripe's own delivery before posting once. That path was verified in Stripe test mode against `examples/stripe-app`; `self-test` uses locally signed events only and is not equivalent.

## Offline `run`

`payment-canary run --offline`, or `PAYMENT_CANARY_OFFLINE=1`, signs synthetic events locally and runs replay, concurrent replay, out-of-order, and signature checks. `--offline` wins over the env var. The env var accepts only `1` or `0`; any other value fails. Default `run` is unchanged and still uses Stripe test mode.

Offline needs no `STRIPE_API_KEY` and does not call Stripe or Mercado Pago, even if those keys are set. The only HTTP is to the configured app URLs, plus the optional Slack report. Event ids and default payment ids are unique per run. Real apps that ignore an unknown payment should set `PAYMENT_CANARY_REPLAY_PAYMENT_INTENT_ID`, `PAYMENT_CANARY_CONCURRENT_REPLAY_PAYMENT_INTENT_ID`, and `PAYMENT_CANARY_PAYMENT_INTENT_ID` to distinct payments that are already seeded and in a fresh state. The composite action picks this up from the env var; `action.yml` is unchanged.

The report says it was an offline run. Round trip, failed deliveries, and drift are not tested. Offline does not prove that Stripe can reach the webhook, that the endpoint secret matches the Dashboard, or that real Stripe payloads are handled. If `STATE_URL` is missing, the report does not claim the business effect was verified.

```bash
uv sync --locked --all-groups
```

In one terminal, start the lab receiver (use the same `whsec_` in both terminals):

```bash
export STRIPE_WEBHOOK_SECRET='whsec_...'
# Optional: export STATE_TOKEN='...' and pass the same value to the canary below.
uv run uvicorn --app-dir examples receiver.app:app --host 127.0.0.1 --port 8765
```

In another terminal:

```bash
export STRIPE_WEBHOOK_SECRET='whsec_...'
export REPLAY_WEBHOOK_URL='http://127.0.0.1:8765/stripe/webhook'
export STATE_URL='http://127.0.0.1:8765/state'
export WEBHOOK_URL='https://example.test/stripe'
# Optional: export STATE_TOKEN='...' when the receiver uses it.
uv run payment-canary self-test
```

`WEBHOOK_URL` is not used to deliver the synthetic pre-post or the replay and out-of-order pair when `REPLAY_WEBHOOK_URL` points at the lab receiver; it must still be a valid `http` or `https` URL if you set it. Full behavior and variables: [docs/configuration.md](docs/configuration.md). CI jobs: [docs/ci.md](docs/ci.md).

## Stripe

Prefer an `rk_test_` key. A run also accepts `sk_test_`. It rejects `sk_live_` and `rk_live_` before any check. The error names the prefix and does not include the key. Permissions, the webhook, and what each check passes and fails: [docs/stripe.md](docs/stripe.md).

In the Dashboard, test mode, subscribe `WEBHOOK_URL` only to `payment_intent.succeeded`. Use that endpoint's `whsec_` on the app and the canary. `stripe listen` uses a different secret.

### Checks

- `stripe roundtrip` creates and confirms a test PaymentIntent with redirects disabled.
- `stripe replay` waits until `STATE_URL` shows Stripe's delivery, POSTs the event once, and fails unless `applied` is 1. `applied` 2 fails. A different replay URL still POSTs twice.
- `stripe concurrent-replay` posts that same event 3 times at once. It fails when `applied` increases by 2 or more.
- `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`. It is ok only when `status` is `succeeded`. It is skipped when `STATE_URL` is empty.
- `stripe failed-deliveries` reads failed or overdue deliveries from the last 24 hours.
- `stripe drift` compares the endpoint `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`.
- `stripe signature-checks` posts one synthetic `payment_intent.succeeded` with a bad signature, with no signature, and with a timestamp 600 seconds old. Each response must be HTTP 4xx. When `STATE_URL` is set, `applied` must stay unchanged. It is skipped when `WEBHOOK_URL` or `STRIPE_WEBHOOK_SECRET` is empty.

In Stripe test mode against the disposable example app (`examples/stripe-app`), not CI: replay was ok at `applied` 1; with `DEDUP_DISABLED=1` replay failed at `applied` 2; `stripe out-of-order` was ok and `STATE_URL` `status` stayed `succeeded`.

### Quick start

In workflows use `uses: herchila/payment-canary@v0`, or pin `@v0.2.0`. `v0` points at `v0.2.0`. Historical notes for the first tag: [docs/release-v0.1.0.md](docs/release-v0.1.0.md). From a checkout: `uv sync --locked --all-groups`, then `uv run payment-canary run`.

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
