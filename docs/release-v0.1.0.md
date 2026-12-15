# Release notes — v0.1.0

First publish of the composite action. Consumers pin the floating tag:

```yaml
uses: herchila/payment-canary@v0
```

A copy-paste workflow is in [`examples/consumer-workflow.yml`](../examples/consumer-workflow.yml).

## Tags

Released **2026-12-15** with annotated tag `v0.1.0` and floating tag `v0` on the same commit. Workflows use `uses: herchila/payment-canary@v0`; pin `@v0.1.0` to freeze that release.

Later compatible 0.x releases move `v0` forward. `v0.1.0` stays where it was. A breaking change gets a new major tag (`v1`) and does not move `v0`.

This file is release notes only; it does not create or move tags.

## What ships

- The action installs its own project from `github.action_path`, so another repository does not check this repo out and does not need `uv` installed ahead of time.
- `stripe-api-key` is required when Stripe checks run. Leave it empty and set `mp-access-token` to run Mercado Pago only. The other inputs default to empty.
- `command` is `run` (every configured check) or `self-test` (synthetic signed events, no Stripe call).
- Report statuses are `ok`, `fail`, `skipped`, and `unverified` in both the job log and the step summary.

## Test keys

Stripe payment creation accepts `sk_test_` and `rk_test_` and rejects `sk_live_` and `rk_live_`. Mercado Pago payment creation accepts `TEST-`, or `APP_USR-` only when `GET /users/me` tags include `test_user`.
