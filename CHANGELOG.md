# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.1] - 2026-12-23

### Changed

- `action.yml`: GitHub Marketplace metadata. Adds `author`, shortens `description` to 95 characters, and adds `branding` (icon `shield`, color `blue`). Inputs and behavior are unchanged.
- README, `docs/ci.md`, and `SECURITY.md`: `v0.3.1` is the current published tag and `v0` points to it. Historical `v0.1.0` release notes are unchanged.

## [0.3.0] - 2026-12-23

### Added

- Opt-in offline `run`: `payment-canary run --offline` or `PAYMENT_CANARY_OFFLINE=1`. `--offline` wins over the env var. The env var accepts only `1` or `0`. Offline signs synthetic events locally, reuses replay, concurrent replay, out-of-order, and signature checks, and does not call Stripe or Mercado Pago. Round trip, failed deliveries, and drift are reported as not tested. Event ids and default payment ids are unique per run. `PAYMENT_CANARY_REPLAY_PAYMENT_INTENT_ID` and `PAYMENT_CANARY_CONCURRENT_REPLAY_PAYMENT_INTENT_ID` select seeded payments for those checks; `PAYMENT_CANARY_PAYMENT_INTENT_ID` still selects the out-of-order payment. The app must have those payments seeded and in a fresh state. Offline does not prove that Stripe can reach the webhook, that the endpoint secret matches the Dashboard, or that real Stripe payloads are handled. Without `STATE_URL` the report does not claim the business effect was verified. The composite action can enable this through the env var.

### Changed

- README, `docs/configuration.md`, and `docs/ci.md`: `v0.3.0` is the current published tag and `v0` points to it. Historical `v0.1.0` release notes are unchanged.

## [0.2.0] - 2026-12-17

### Added

- `stripe.signature_checks` posts one synthetic `payment_intent.succeeded` with an invalid signature, with no `Stripe-Signature` header, and with a timestamp 600 seconds old. Each response must be HTTP 4xx. When `STATE_URL` is set, `applied` must not change. A 2xx or 5xx fails. No PaymentIntent is created. An empty `WEBHOOK_URL` or `STRIPE_WEBHOOK_SECRET` skips the check.
- `stripe.concurrent_replay` posts one signed event 3 times at once and reads `STATE_URL` before and after. It fails when `applied` increases by 2 or more. `examples/stripe-app` `RACE_CHECK_THEN_INSERT=1` (default off) is a check-then-insert handler that sequential replay passes and this check fails.

### Changed

- Replay failures name a lost event when the app acknowledges the webhook and `applied` stays 0, and duplicate processing when the payment is applied more than once (`applied` increased by 2 or more, or `applied` is 2 or more on the single-post replay). The run summary includes how many checks were not tested (`skipped` plus `unverified`). Exit codes are unchanged.
- `stripe.concurrent_replay` now uses the same `Lost event` and `Duplicate processing` messages as the other replay checks.
- README, docs, SECURITY.md, and `examples/consumer-workflow.yml`: tags `v0` and `v0.1.0` are published; removed pre-release wording about missing tags.
- README: document `self-test` as a no-Stripe-account try path; link from `docs/configuration.md`.
- `docs/state-endpoint.md`: state that the real-app `stripe.replay` path was verified in Stripe test mode against `examples/stripe-app`, and distinguish it from `self-test`.

## [0.1.0] - 2026-12-15

### Added

- Stripe checks, covered by mocked HTTP tests: create and confirm a test PaymentIntent with redirect methods disabled (`stripe roundtrip`), POST one signed event twice (`stripe replay`), POST `payment_intent.succeeded` before `payment_intent.created` (`stripe out-of-order`), list failed or overdue deliveries from the last 24 hours (`stripe failed-deliveries`), and compare a webhook endpoint `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION` (`stripe drift`). Payment creation accepts `sk_test_` and `rk_test_` and rejects `sk_live_` and `rk_live_` before the request. The read checks reject `sk_live_` and accept `rk_live_`. (#1, #2, #4, #9)
- `STATE_URL` contract v2. `GET` with `provider` and `ref`, optional `Authorization: Bearer` (`STATE_TOKEN`, not logged). The body is `status`, `deliveries`, `applied`, and `updated_at`. Replay reads it before its two posts and again after them. A 404 before the posts counts as 0 and 0. The check is ok when deliveries increase by at least 2, applied increases by at most 1, and applied afterwards is at least 1. Replaying an event the app already applied is ok. `applied` counts business-effect applications, not status transitions. (#10, #15, #18)
- Mercado Pago checks when `MP_ACCESS_TOKEN` is set: `mp roundtrip` (`POST /v1/orders`), `mp replay` (one signed notification, posted twice), and `mp reconcile` (payments from the last 24 hours). Creating a payment accepts `TEST-`, or `APP_USR-` only after `GET /users/me` tags contain `test_user`. (#5, #19)
- After the order is processed, the numeric Payments id is loaded with `GET /v1/payments/search?sort=date_created&criteria=desc&external_reference=<ref>`. Empty results are retried for up to 10 seconds. Replay signs that numeric id. The Orders transaction id (`PAY01...`) is not used. (#20)
- `PAYMENT_CANARY_MP_AMOUNT` and the action input `mp-amount`, default `50`, sent as `"50.00"` major units. `PAYMENT_CANARY_AMOUNT` stays Stripe minor units (`50` is $0.50 when the currency is `usd`). On the 2026-12-14 sandbox run, amount `1` was rejected (`invalid_transaction_amount`) and `5`, `10`, and `50` ARS were accepted. (#20)
- Composite action used as `herchila/payment-canary@v0` (floating) or `@v0.1.0` (pinned). Tags are documented in `docs/release-v0.1.0.md`. The report goes to stdout and, on GitHub Actions, to the step summary. An optional Slack incoming webhook gets a short summary; the URL is not logged. Statuses are `ok`, `fail`, `skipped`, and `unverified`. `skipped` and `unverified` do not by themselves change the exit code. (#8, #14)
- Lab receiver in `examples/receiver` and CI jobs `check`, `check-actionlint`, `check-smoke`, and `check-smoke-dedup-off`. `self-test` posts one synthetic signed `succeeded` event (redirects are not followed), then replay and out-of-order, and does not call Stripe. With dedup, replay is ok (`applied` does not increase). With dedup off, replay fails because `applied` increases by 2. (#11, #13, #17)
- On 2026-12-14, locally, against a real app with Mercado Pago sandbox: `mp roundtrip`, `mp replay`, and `mp reconcile` were ok, and replay failed when the app applied the same payment twice. The webhook was the canary's signed POST. Applied was counted in the app's canary recorder, not fulfillment.
- Disposable Stripe app in `examples/stripe-app` (FastAPI and SQLite). It creates a test PaymentIntent, verifies `Stripe-Signature` at `/webhooks/stripe`, applies each payment once, and serves `STATE_URL` behind a bearer token compared with `hmac.compare_digest`. `DEDUP_DISABLED=1` removes dedup, so the same event is applied twice. `docs/guide-real-app-stripe.md` describes a temporary public tunnel and a secret key with custom permissions: on the API keys page, Create secret key, then custom permissions. The key starts with `rk_test_` (Payment Intents Write, Events Read, Webhook Endpoints Read; no Webhook Endpoints Write). Prefer that limited key over a full-access `sk_test_` key. A run accepts `sk_test_` and `rk_test_`. Status follows the event `created` timestamp and does not regress from `succeeded`. A stale or out-of-order delivery increments `deliveries` and does not increment `applied`. In a Stripe test-mode run against `examples/stripe-app` (not CI), replay was ok at `applied` 1 and failed at `applied` 2 with `DEDUP_DISABLED=1`, and `stripe out-of-order` was ok with `status` `succeeded`.

### Changed

- The README leads with Stripe: a CI badge, a short quick start, and the check list. Detail is in `docs/stripe.md` (keys, permissions, the `payment_intent.succeeded` webhook, env vars, pass and fail for each check, and `STATE_URL`). Mercado Pago in the README is one link. The previous README detail is in `docs/mercadopago.md`, including that the canary signs and POSTs that webhook and Mercado Pago does not.
- `stripe-api-key` / `STRIPE_API_KEY` is required only when Stripe checks run. A `run` with `MP_ACCESS_TOKEN` set and no Stripe key runs Mercado Pago only. A Stripe run with no key fails before any provider call and does not print secret values.
- A run rejects `sk_live_` and `rk_live_` before any check. The error names the prefix and does not include the key. `stripe roundtrip` passes `WEBHOOK_URL` through when that command is used on its own.
- When `STATE_URL` is set and the replay URL is `WEBHOOK_URL`, `stripe.replay` waits until that endpoint shows Stripe's delivery, POSTs the event once, and fails unless `applied` is 1. `applied` 2 is a failure. A different replay URL still POSTs twice.

### Security

- Test and sandbox credentials only. Webhook secrets and `STATE_TOKEN` are not written to the report. The lab receiver compares the bearer token with `hmac.compare_digest`.
