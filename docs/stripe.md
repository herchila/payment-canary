# Stripe

Stripe checks run when `STRIPE_API_KEY` is set. An empty key with `MP_ACCESS_TOKEN` set runs Mercado Pago only. CI does not call Stripe. The unit tests mock HTTP.

The canary creates the test PaymentIntent. Stripe delivers `payment_intent.succeeded` to your endpoint. The canary signs the replay and the out-of-order posts. Those later posts are not a second delivery from Stripe.

## Keys

Prefer an `rk_test_` key. A run also accepts `sk_test_`. It rejects `sk_live_` and `rk_live_` before any check. The error names the prefix and does not include the key.

On the API keys page, select Create secret key, then custom permissions ([API keys](https://docs.stripe.com/keys), checked 2026-12-15). The limited key starts with `rk_test_`. Full access starts with `sk_test_` and can call every API. Use the limited key.

| Resource | Permission | Used for |
| --- | --- | --- |
| Payment Intents | Write | `POST /v1/payment_intents` and confirm |
| Events | Read | list and retrieve `payment_intent.succeeded` |
| Webhook Endpoints | Read | match `WEBHOOK_URL` when more than one endpoint is enabled |

Write includes Read. Leave every other resource at None, including Webhook Endpoints Write. That permission can register another endpoint.

## Webhook

In the Dashboard, test mode, add one endpoint at `WEBHOOK_URL` and subscribe it only to `payment_intent.succeeded`.

That is the event replay waits for. `stripe out-of-order` posts `payment_intent.created` itself. If the endpoint is also subscribed to `payment_intent.created`, Stripe delivers that event too, and a handler that applies both can leave `applied` at 2 before the replay. The replay then fails because it requires `applied` 1.

Reveal that endpoint's signing secret and use the same `whsec_` on the app and the canary. `stripe listen` prints a different secret. Do not use it. Stripe's own delivery is signed with the Dashboard secret, and the canary signs the replay with the secret you configure.

## Environment

Names and defaults: [configuration.md](configuration.md). The action inputs are in [`action.yml`](../action.yml).

| Variable | Role |
| --- | --- |
| `STRIPE_API_KEY` | `rk_test_` or `sk_test_`. Required when these checks run. |
| `STRIPE_WEBHOOK_SECRET` | Dashboard `whsec_` for `WEBHOOK_URL`. |
| `WEBHOOK_URL` | Public URL Stripe calls. Roundtrip, drift, and signature checks use it. Replay and out-of-order use it when `REPLAY_WEBHOOK_URL` is empty. |
| `REPLAY_WEBHOOK_URL` | Leave empty on a real app so replay uses `WEBHOOK_URL`. The lab demo points it at the local receiver. |
| `STATE_URL` | Snapshot the checks read. |
| `STATE_TOKEN` | Optional bearer. Sent as `Authorization` and not logged. |
| `PAYMENT_CANARY_STRIPE_API_VERSION` | Version drift expects. Drift fails when it is empty. |
| `PAYMENT_CANARY_EXPECTED_STATUS` | Status out-of-order requires. Default `succeeded`. |
| `PAYMENT_CANARY_AMOUNT` | Minor units. Default `50` ($0.50 when the currency is `usd`). |
| `PAYMENT_CANARY_EVENT_ID` | Optional event to replay instead of the one from the round trip. |
| `PAYMENT_CANARY_PAYMENT_INTENT_ID` | Optional PaymentIntent for out-of-order. |

## Run it

In workflows use `uses: herchila/payment-canary@v0`, or pin `@v0.1.0`. See [release-v0.1.0.md](release-v0.1.0.md). From a checkout of this repository: `uv sync --locked --all-groups`, then `uv run payment-canary run`.

```bash
uv run payment-canary stripe roundtrip
uv run payment-canary stripe replay
uv run payment-canary stripe concurrent-replay
uv run payment-canary stripe out-of-order
uv run payment-canary stripe failed-deliveries
uv run payment-canary stripe drift
uv run payment-canary stripe signature-checks
```

`run` executes the configured checks. The action accepts `run` and `self-test` only. `self-test` does not call Stripe.

## Checks

These pass and fail lines are what the unit tests assert. They are not a recorded call to `api.stripe.com`, except the replay note under that check.

### stripe roundtrip

Creates a test PaymentIntent with redirect methods disabled, confirms it, and waits until `payment_intent.succeeded` has no pending webhook deliveries. When `WEBHOOK_URL` is set, the matching endpoint's delivery must succeed.

Pass: the PaymentIntent status is `succeeded`, and the event is delivered (`pending_webhooks=0`, or that endpoint's delivery succeeded).

Fail: the PaymentIntent status is not `succeeded`, the object is livemode, the target delivery fails or stays pending until the timeout, or `WEBHOOK_URL` matches more than one enabled endpoint.

### stripe replay

The duplicate check. Two paths.

When `STATE_URL` is set and the replay URL is `WEBHOOK_URL`, the check waits until that endpoint shows Stripe's delivery (`deliveries` at least 1 and `applied` at least 1), POSTs the signed event once, and reads `STATE_URL` again.

Pass: `applied` is 1, and `deliveries` increased by at least 1.

Fail: `applied` is not 1, including `applied` 2 (`STATE_URL applied is 2; expected 1.`). Also fails when a delivery was stored and `applied` is still 0, or when Stripe's delivery does not appear before the timeout. A timeout sends no POST.

A Stripe test-mode run against `examples/stripe-app`, not part of CI, was ok at `applied` 1 and failed at `applied` 2 with `DEDUP_DISABLED=1`.

Otherwise the check POSTs the same signed event twice. The lab demo uses this path because its replay URL is the local receiver, not `WEBHOOK_URL`.

Pass: deliveries increase by at least 2, applied increases by at most 1, and applied afterwards is at least 1.

Fail: applied increases by 2 or more, a counter decreases, or applied is still 0 after the two deliveries. Without `STATE_URL` the two posts can be 2xx and the check is `unverified`. `unverified` is not `ok`, and it does not by itself fail the process.

### stripe concurrent-replay

POSTs the same signed event 3 times at once, after the round trip and before sequential replay. Pass when deliveries increase by at least 3, applied increases by at most 1, and applied is 1 if it started at 0. Fail when applied increases by 2 or more, a counter decreases, or applied is still 0. No `STATE_URL` is `unverified`. `RACE_CHECK_THEN_INSERT=1` on `examples/stripe-app` (default off) is the check-then-insert handler pytest fails this check against. It does not call Stripe.

### stripe out-of-order

POSTs `payment_intent.succeeded`, then `payment_intent.created` with status `requires_payment_method` and an older `created` timestamp. Skipped when `STATE_URL` is empty, and then it sends nothing.

Pass: `STATE_URL` `status` equals `PAYMENT_CANARY_EXPECTED_STATUS` (default `succeeded`). The check does not compare `deliveries` or `applied`.

Fail: `status` is different. The message includes the status that was stored and the one that was expected.

The example app keeps the latest event `created` time and does not regress from `succeeded`. A stale event increments `deliveries` and does not increment `applied`. In the same Stripe test-mode run against `examples/stripe-app` as replay (not CI), this check was ok: posting `payment_intent.succeeded` before `payment_intent.created` left `STATE_URL` `status` at `succeeded`.

### stripe failed-deliveries

Reads events from the last 24 hours. It does not create a payment.

Pass: no delivery in that window failed, and none is still pending past the timeout.

Fail: one or more deliveries failed or are overdue. The detail lists them. A livemode event fails the check.

### stripe drift

Reads webhook endpoints and compares `api_version` with `PAYMENT_CANARY_STRIPE_API_VERSION`. It does not create a payment.

Pass: the chosen enabled endpoint's `api_version` equals that value.

Fail: the value is empty, the endpoint version differs or is unset, `WEBHOOK_URL` matches none or more than one enabled endpoint, or a livemode endpoint is selected. With no `WEBHOOK_URL`, exactly one enabled endpoint is required.

### stripe signature-checks

Posts one synthetic `payment_intent.succeeded` (`pi_canary_sigcheck_...`) three times: a `whsec_wrong_...` signature, no `Stripe-Signature` header, and a signature 600 seconds old. It does not create a PaymentIntent. Pass when every response is HTTP 400–499 and, if `STATE_URL` is set, `applied` is unchanged. A 2xx or 5xx fails, and so does a change in `applied`. Skipped when `WEBHOOK_URL` or `STRIPE_WEBHOOK_SECRET` is empty. The secret and signature are not logged.

## STATE_URL

One GET. Full rules: [state-endpoint.md](state-endpoint.md).

```text
GET {STATE_URL}?provider=stripe&ref=pi_...
Authorization: Bearer <STATE_TOKEN>    # only when STATE_TOKEN is set
```

```json
{"status": "succeeded", "deliveries": 2, "applied": 1, "updated_at": "2026-12-03T18:00:00Z"}
```

`ref` is the PaymentIntent id. `applied` counts business-effect applications, not status transitions. `deliveries` counts accepted webhook posts, including duplicates and events that do not change status.

## Disposable app

Tunnel, shared `whsec_`, and the example app: [guide-real-app-stripe.md](guide-real-app-stripe.md). Do not point `WEBHOOK_URL` at `examples/receiver` for that proof. The receiver is the lab process.
