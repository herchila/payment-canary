# payment-canary

A webhook handler can drop an event, apply it twice, or keep an older status because a later event arrived first.
payment-canary creates a small test payment, delivers the signed webhook (once, twice, and out of order), and asks your app what it stored.

## A report

Step summary from a Stripe test-mode run on 2026-12-03. The duration column is omitted here; the tool prints it.

| Check | Status | Detail |
| --- | --- | --- |
| stripe.roundtrip | ok | PaymentIntent pi_3UigS8I9sTlZ3apz1pbrAGbx succeeded |
| stripe.replay | unverified | Delivered the event twice (both 2xx). STATE_URL is not set, so idempotency is unverified. |
| stripe.out_of_order | skipped | STATE_URL is not set, so the final state cannot be checked. |
| stripe.failed_deliveries | ok | No failed or overdue webhook deliveries in the last 24h. |
| stripe.drift | ok | Webhook endpoint we_1UiefFI9sTlZ3apzIyekoA4p api_version is 2026-11-18.endive. |

**3 ok, 0 fail, 1 skipped, 1 unverified**

`unverified` means the duplicate was accepted and the idempotency check did not run. It is not a success.

## Quickstart with Stripe

About five minutes, in your application repository. Use test keys only.

1. In Stripe test mode, add a webhook endpoint aimed at your app. Copy the signing secret.
2. Add a `STATE_URL` endpoint (contract below).
3. Copy [`examples/consumer-workflow.yml`](examples/consumer-workflow.yml) to `.github/workflows/payment-canary.yml`.
4. Set secrets: `STRIPE_API_KEY` (`sk_test_` or `rk_test_`), `STRIPE_WEBHOOK_SECRET`, `WEBHOOK_URL`, `STATE_URL`, `STATE_TOKEN`. Pin `stripe-api-version` to the version on that endpoint (the run above used `2026-11-18.endive`).
5. Run the workflow. Read the job log. The same table is appended to the step summary.

Each run creates a test payment and posts one signed event a second time. Run it in staging, or in production only with test mode. Do not use a live key.

The workflow in this repository is a lab demo. It starts [`examples/receiver`](examples/receiver/app.py) on the runner and points replay and `STATE_URL` at that process. That receiver is a reference implementation, not a production server. The real path is your own webhook URL plus your own `STATE_URL`.

```bash
uv sync --locked --all-groups
# STRIPE_API_KEY must be a test key (sk_test_ or rk_test_).
uv run payment-canary run
```

Calling the action from another repo needs the floating tag `v0`. See [docs/release-v0.1.0.md](docs/release-v0.1.0.md). That tag is not created by this repository's docs.

## STATE_URL

`GET {STATE_URL}?provider=stripe|mercadopago&ref=...`

Optional `Authorization: Bearer <STATE_TOKEN>` when `STATE_TOKEN` is set. The token is not logged. Redirects are not followed.

```json
{"status": "succeeded", "deliveries": 2, "applied": 1, "updated_at": "2026-12-03T18:00:00Z"}
```

`applied` counts how many times the handler applied the payment's business effect. It is not a count of status transitions. Applying that effect again for a payment that is already `succeeded` increments `applied` even though `status` stays `succeeded`. An idempotent handler that skips the duplicate leaves `applied` unchanged, and `deliveries` still increases. `created` then `succeeded` is 2 when both effects ran. Replay reads the endpoint before its two posts and again after them, and judges the difference. A 404 before the posts counts as 0 and 0. Replaying an event the app already applied is the normal case: Stripe already delivered that event, so the two posts add deliveries and applied stays put. Two applications during those posts fail the check.

| Replay verdict (`stripe.replay`, `mp.replay`) | When |
| --- | --- |
| `ok` | Δdeliveries >= 2, Δapplied <= 1, and applied after the replay is at least 1 |
| `fail` | Δapplied >= 2, a counter decreased, or applied is still 0 after the two deliveries |
| `unverified` | Δdeliveries < 2, unless Δapplied >= 2 (that is `fail`). Also a before or after body that is unreadable or v1 |

This does not detect an app that re-applies an old event exactly once. That replay increases applied by 1, which is also what a first apply looks like, so the check stays ok.

`stripe.out_of_order` is ok when `status == PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). It reads this v2 object once and does not compare `deliveries` or `applied`. A body it cannot parse is `unverified`.

Stripe `ref` is the PaymentIntent id (`pi_...`). Mercado Pago `ref` is the payment `external_reference` (`payment-canary-<hex>`), not the Mercado Pago payment id. Mercado Pago replay verdicts are unit-tested with mocks. On 2026-12-14 a local run against a real app, using Mercado Pago sandbox credentials, had `mp replay` ok on a healthy app and fail when the app applied the same payment twice. The webhook was delivered by the canary's signed POST, not by Mercado Pago. The app counted `applied` in its canary recorder, not in order fulfillment (unverified). Without `STATE_URL`, replay is `unverified` and out-of-order is `skipped`.

Contract v2 removed `count` and `event_ids`. Field rules and a short migration note: [docs/state-endpoint.md](docs/state-endpoint.md).

## Statuses

| Status | Meaning |
| --- | --- |
| `ok` | The check finished and the assertion held. |
| `fail` | The assertion did not hold, or that check's configuration was rejected. The process exits non-zero. |
| `skipped` | A required optional input was absent, so the check did not call the provider. |
| `unverified` | Idempotency was not checked: `STATE_URL` was unset, deliveries increased by less than 2, or a before or after body was unreadable or v1. This is not `ok`. |

`skipped` and `unverified` are reported and do not by themselves change the exit code.

## More

- [Environment variables](docs/configuration.md)
- [Mercado Pago](docs/mercadopago.md)
- [Credentials](docs/credentials.md)
- [Webhook delivery counting](docs/webhook-deliveries.md)
- [Run against your app (Mercado Pago sandbox)](docs/guide-real-app-mercadopago.md)
- [CI and the lab demo](docs/ci.md)
- [v0.1.0 release notes](docs/release-v0.1.0.md)
- [Security](SECURITY.md)

MIT. Copyright (c) 2026 Hernán Chilabert.
