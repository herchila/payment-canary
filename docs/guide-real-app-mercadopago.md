# Run against your app (Mercado Pago sandbox)

This is the path for a real application. It uses your webhook endpoint and your `STATE_URL`. It does not use [`examples/receiver`](../examples/receiver/app.py). That receiver is a lab reference and is not for production.

Run this in staging, or in production only while the provider is in test mode. Each run creates a test payment and sends the same notification a second time. The second delivery is the replay check. Your handler has to treat it as the same payment.

## Secrets

Set these as repository secrets, or on a staging GitHub Environment. Values are test credentials only.

| Secret | When | What to store |
| --- | --- | --- |
| `STRIPE_API_KEY` | Always for the action | Stripe test key (`sk_test_` or `rk_test_`). `run` always executes the Stripe checks, including when you are here for Mercado Pago. |
| `STRIPE_WEBHOOK_SECRET` | Stripe replay | Signing secret of the endpoint in `WEBHOOK_URL`. |
| `WEBHOOK_URL` | Stripe round trip and drift | Public `https` URL of your Stripe webhook. |
| `MP_ACCESS_TOKEN` | Mercado Pago | `TEST-` (legacy) or `APP_USR-` only when `GET /users/me` tags include `test_user`. Any other `APP_USR-` is refused before a payment is created. See [credentials](credentials.md). |
| `MP_WEBHOOK_SECRET` | `mp replay` | Webhook secret from the Mercado Pago application. |
| `MP_WEBHOOK_URL` | `mp replay` | Public `https` URL of your Mercado Pago webhook. |
| `STATE_URL` | A verified result | Your read-only state endpoint. |
| `STATE_TOKEN` | Recommended | Bearer token the endpoint requires. The canary sends it and does not log it. |
| `SLACK_WEBHOOK_URL` | Optional | `https` Slack incoming webhook. |

In the workflow, set `stripe-api-version` to the API version configured on the Stripe webhook endpoint. Drift fails when they differ. The sample workflow uses `2026-11-18.endive`.

Leave the Mercado Pago secrets unset to run Stripe only.

## STATE_URL in the app

Add one read-only GET. Guard it with an environment flag that is on only in sandbox, and require the bearer token. When the flag is off, respond 404.

```text
GET {STATE_URL}?provider=mercadopago&ref={external_reference}
Authorization: Bearer <STATE_TOKEN>
```

`ref` is the payment's `external_reference`, not the Mercado Pago payment id. Payments this canary creates use a reference shaped `payment-canary-<hex>`.

```json
{
  "status": "approved",
  "deliveries": 2,
  "applied": 1,
  "updated_at": "2026-12-03T18:00:00Z"
}
```

| Field | Rule |
| --- | --- |
| `status` | Latest status you stored for that ref. For a canary payment that is `approved`. Replay does not compare it. Reconcile requires it to equal the payment's Mercado Pago status. |
| `deliveries` | Webhook deliveries for that ref, including duplicates. |
| `applied` | Times the handler applied the payment's business effect. A second fulfillment of an already-`succeeded` or already-`approved` payment increments it even though `status` does not change. An idempotent handler that skips the duplicate does not. `created` then `succeeded` is 2 when both effects ran. |
| `updated_at` | ISO-8601 time of the last change. The canary requires a non-empty string and does not compare it. A missing value is `unverified`. |

Replay reads this endpoint before its two posts and again after them. A 404 on the before read counts as 0 and 0. The check is ok when deliveries increased by at least 2, applied increased by at most 1, and applied afterwards is at least 1. Replaying an event the app already applied (Δapplied 0) is ok. Δapplied of 2 or more fails. Applied still 0 after two deliveries fails. A counter that decreases fails. Δdeliveries below 2 is `unverified`, unless Δapplied is 2 or more, which fails. A v1 or unreadable body, before or after, is `unverified`. An error on the before read fails the check and sends no POST. Mercado Pago verdicts are unit-tested with mocks. On 2026-12-14, locally, against a real app with Mercado Pago sandbox, `mp roundtrip`, `mp replay`, and `mp reconcile` were ok, and replay failed when the app applied the same payment twice. The webhook was delivered by the canary's signed POST, not by Mercado Pago. Applied was counted in the app's canary recorder, not fulfillment (unverified). The signed `data.id` is the numeric Payments id, not the Orders transaction id.

Record the notification id in the same transaction as the status update. Do not trust the notification body for the status: read the payment from the API. A confirmed test user can return `live_mode` true. Do not store `live_mode` true unless that account was confirmed as `test_user`.

Stripe uses the same endpoint with `provider=stripe` and `ref` set to the PaymentIntent id. Out-of-order is ok only when `status` equals `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`).

A database sketch is in [state-endpoint.md](state-endpoint.md). It is not the lab receiver.

## Trigger the workflow

1. Copy [`examples/consumer-workflow.yml`](../examples/consumer-workflow.yml) into the application repository as `.github/workflows/payment-canary.yml`.
2. Publish the `v0` tag on this repository first. The workflow cannot start before that tag exists. See [release-v0.1.0.md](release-v0.1.0.md).
3. In the application repository, open Actions, select the workflow, and run it.

The demo workflow in this repository is a different file. It points `STATE_URL` at the lab receiver and will not tell you what your app stored.

Until `v0` exists, the same checks can be run from a checkout of this repository:

```bash
uv sync --locked --all-groups
uv run payment-canary run
```

Export the variables in [configuration.md](configuration.md). Still test keys only.

## Read the result

The job log is the report. One line per check, then a summary:

```text
mp.replay: ok — Replay deliveries increased by 2 and applied increased by 0.
Summary: N ok, 0 fail
```

Stripe checks are in the same report. `N` is how many checks finished `ok`.

| Status | What to do |
| --- | --- |
| `ok` | That assertion held. |
| `fail` | Read the `error:` line under it. The job exits non-zero. |
| `skipped` | An optional input was missing, so the check did not call the provider. Reconcile is skipped when `STATE_URL` is empty. |
| `unverified` | Idempotency was not checked: `STATE_URL` was empty, deliveries increased by less than 2, or a state field was missing or not an integer. This is not `ok`. |

`skipped` and `unverified` do not by themselves fail the job. The step summary repeats the rows as a markdown table when GitHub sets `GITHUB_STEP_SUMMARY`.

Reconcile includes every payment on the access token from the last 24 hours. Use a sandbox account whose only recent payments are the canary's, or those other payments are part of the result.
