# payment-canary

payment-canary sends the same payment webhook twice to your app in sandbox and fails if your app applies the payment twice. A handler that drops the event, applies it twice, or keeps an older status shows up in the report. Longer notes stay in [docs/](docs/configuration.md).

## Mercado Pago

About two minutes, in your application repository. Use a sandbox token only. The action installs itself from `github.action_path`. Do not check this repository out, and do not start `examples/receiver` (that process speaks Stripe only).

`uses: herchila/payment-canary@v0` needs the floating tag `v0`. That tag is not created yet. See [docs/release-v0.1.0.md](docs/release-v0.1.0.md). Until it exists, the same command from a checkout of this repository is `uv sync --locked --all-groups` and then `uv run payment-canary run`.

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
          mp-access-token: ${{ secrets.MP_ACCESS_TOKEN }}
          mp-webhook-secret: ${{ secrets.MP_WEBHOOK_SECRET }}
          mp-webhook-url: ${{ secrets.MP_WEBHOOK_URL }}
          mp-amount: "50"
          state-url: ${{ secrets.STATE_URL }}
          state-token: ${{ secrets.STATE_TOKEN }}
```

Those `with` names are the inputs in [`action.yml`](action.yml). Required secrets for a verified run: `MP_ACCESS_TOKEN`, `MP_WEBHOOK_SECRET`, `MP_WEBHOOK_URL`, and `STATE_URL`. `STATE_TOKEN` is optional. `stripe-api-key` is not used. `mp-amount` defaults to `50` (major units of the account currency, sent as `"50.00"`). `command` defaults to `run`.

`STATE_URL` is one GET. Full rules: [docs/state-endpoint.md](docs/state-endpoint.md).

```text
GET {STATE_URL}?provider=mercadopago&ref=payment-canary-<hex>
Authorization: Bearer <STATE_TOKEN>    # only when STATE_TOKEN is set
```

```json
{"status": "approved", "deliveries": 2, "applied": 1, "updated_at": "2026-12-03T18:00:00Z"}
```

`ref` is the payment `external_reference`, not the Mercado Pago payment id. `applied` counts business-effect applications. Replay reads the endpoint before its two posts and again after them. It is ok when deliveries increase by at least 2, applied increases by at most 1, and applied afterwards is at least 1. A 404 before the posts counts as 0 and 0.

A double apply fails the job. The log line from the unit tests is:

```text
mp.replay: fail — STATE_URL applied increased by 2 during the replay.
  error: STATE_URL applied increased by 2 during the replay.
```

The process exits non-zero. On 2026-12-14 a local sandbox run against a real app printed that failure when the app applied the same payment twice, and `mp roundtrip`, `mp replay`, and `mp reconcile` were ok when it applied the payment once. The webhook was the canary's signed POST. Applied was counted in the app's canary recorder, not fulfillment. Without `STATE_URL`, replay is `unverified` (the duplicate was accepted and idempotency was not checked). `unverified` is not `ok`, and it does not by itself fail the process.

Step by step for a real app: [docs/guide-real-app-mercadopago.md](docs/guide-real-app-mercadopago.md). What each check does: [docs/mercadopago.md](docs/mercadopago.md).

## Stripe

Stripe checks exist. CI does not call Stripe. The unit tests mock Stripe HTTP and prove the following:

- A run rejects `sk_live_` and `rk_live_` before any check. The error names the prefix and does not include the key. `stripe roundtrip` accepts `sk_test_` and `rk_test_`.
- `stripe replay` has two paths. When `STATE_URL` is set and the replay URL is `WEBHOOK_URL`, it waits until that endpoint shows Stripe's own delivery, POSTs the event once, and fails unless `applied` is 1. `applied` 2 is a failure. Otherwise it POSTs the event twice and fails when `applied` increases by 2 or more. The lab demo uses the second path.
- `stripe out-of-order` sends `payment_intent.succeeded` before `payment_intent.created`. It is ok only when `STATE_URL` `status` equals `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). It is skipped when `STATE_URL` is empty.
- `stripe failed-deliveries` and `stripe drift` only read. A run still rejects `sk_live_` and `rk_live_` before those checks. Drift fails when `stripe-api-version` is empty or differs from the endpoint `api_version`.
- `self-test` does not call Stripe. CI job `check-smoke` runs it against the lab receiver and expects `stripe.replay` and `stripe.out_of_order` to be ok, including the text `applied increased by 0`. Job `check-smoke-dedup-off` expects replay to fail because `applied` increases by 2.

A live Stripe test-mode round trip is not part of CI. To run the Stripe checks, set `stripe-api-key` (`sk_test_` or `rk_test_`), `stripe-webhook-secret`, `webhook-url`, and `stripe-api-version`. Names and defaults: [docs/configuration.md](docs/configuration.md). A copy-paste workflow that sets both providers is [`examples/consumer-workflow.yml`](examples/consumer-workflow.yml). A disposable app, the tunnel, and the secret key with custom permissions are in [docs/guide-real-app-stripe.md](docs/guide-real-app-stripe.md).

## Safety

Use sandbox or test keys only. Do not put a live provider secret in the workflow.

A run rejects `sk_live_` and `rk_live_` before any check ([Stripe API keys](https://docs.stripe.com/keys)). For Mercado Pago, an `APP_USR-` token is used to create a payment only after `GET /users/me` returns `tags` containing `test_user`. Any other `APP_USR-` token is rejected before `POST /v1/card_tokens` and `POST /v1/orders`. A legacy `TEST-` token does not make that call. Mercado Pago's credentials page says the test access token starts with `APP_USR` ([Credentials](https://www.mercadopago.com.ar/developers/en/docs/checkout-api-orders/additional-content/your-integrations/credentials)). This canary does not treat that prefix as proof of a test account. Webhook secrets and `STATE_TOKEN` are sent as headers and are not written to the report.

## More

- [Configuration](docs/configuration.md)
- [Credentials](docs/credentials.md)
- [CI and the lab demo](docs/ci.md)
- [Changelog](CHANGELOG.md)
- [Security](SECURITY.md)

MIT. Copyright (c) 2026 Hernán Chilabert.
