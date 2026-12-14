# Release notes — v0.1.0

First publish of the composite action. Consumers pin the floating tag:

```yaml
uses: herchila/payment-canary@v0
```

A copy-paste workflow is in [`examples/consumer-workflow.yml`](../examples/consumer-workflow.yml).

## Tags

This document does not create a tag or a GitHub Release.

When you publish this commit:

1. Tag it `v0.1.0`.
2. Point the floating tag `v0` at the same commit.
3. Later compatible 0.x releases move `v0` forward to the new commit. `v0.1.0` stays where it was.
4. A breaking change gets a new major tag (`v1`) and does not move `v0`.

`v0` is what workflows use. `v0.1.0` is the immutable release those notes describe. Until both tags exist, `uses: herchila/payment-canary@v0` cannot run.

## What ships

- The action installs its own project from `github.action_path`, so another repository does not check this repo out and does not need `uv` installed ahead of time.
- The only required input is `stripe-api-key` (a Stripe test key). Webhook URL, signing secret, `STATE_URL`, Slack, and Mercado Pago inputs default to empty.
- `command` is `run` (every configured check) or `self-test` (synthetic signed events, no Stripe call).
- Report statuses are `ok`, `fail`, `skipped`, and `unverified` in both the job log and the step summary.

## Test keys

Stripe payment creation accepts `sk_test_` and `rk_test_` and rejects `sk_live_` and `rk_live_`. Mercado Pago payment creation accepts `TEST-`, or `APP_USR-` only when `GET /users/me` tags include `test_user`.
