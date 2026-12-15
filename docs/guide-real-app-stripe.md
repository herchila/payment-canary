# Run against a disposable Stripe app

This app is `examples/stripe-app`. It is not [`examples/receiver`](../examples/receiver/app.py). The receiver is the lab process. This app stores payments in SQLite, verifies `Stripe-Signature`, and serves `STATE_URL`.

Use a test key only. What each check passes and fails: [stripe.md](stripe.md). A test-mode run of replay was ok at `applied` 1 and failed at `applied` 2 with `DEDUP_DISABLED=1`. The out-of-order rule below is unit-tested and has not been rerun against Stripe. The unit tests mock HTTP and do not call `api.stripe.com`.

## Start the app and a tunnel

```bash
uv sync --locked --all-groups
export STRIPE_WEBHOOK_SECRET=whsec_...
export STATE_TOKEN=choose-a-long-token
export DEDUP_DISABLED=0
uv run uvicorn --app-dir examples/stripe-app app:app --host 127.0.0.1 --port 8080
```

In another shell, open a temporary public URL. Either of these works:

```bash
cloudflared tunnel --url http://127.0.0.1:8080
ngrok http 8080
```

Use the `https` URL the tunnel prints.

| Canary setting | Value |
| --- | --- |
| `WEBHOOK_URL` | `https://<tunnel>/webhooks/stripe` |
| `STATE_URL` | `https://<tunnel>/state` |
| `STATE_TOKEN` | the same token as the app |
| `STRIPE_WEBHOOK_SECRET` | the same `whsec_` as the app |
| `REPLAY_WEBHOOK_URL` | leave empty, so replay uses `WEBHOOK_URL` |

In the Stripe Dashboard, test mode, add a webhook endpoint at that `WEBHOOK_URL` and subscribe it to `payment_intent.succeeded`. Reveal that endpoint's signing secret and put it in both `STRIPE_WEBHOOK_SECRET` values. `stripe listen` prints a different `whsec_`. Do not use that secret. The canary signs the replay with the secret you give it, and the app verifies with the same value. Stripe's own delivery is signed with the Dashboard endpoint secret, so all three must be that one secret.

## Secret key

Create a secret key with custom permissions. On the API keys page, select Create secret key. On Assign permissions to your key, choose custom permissions ([API keys](https://docs.stripe.com/keys), checked 2026-12-15). The key starts with `rk_test_`. Full access creates an `sk_test_` key that can call every API. Prefer the limited `rk_test_` key.

The names in the table are the ones on that screen. Write includes Read. `PaymentIntent.create` maps to Payment Intents: Write.

| Resource | Permission | Used for |
| --- | --- | --- |
| Payment Intents | Write | `POST /v1/payment_intents` and confirm |
| Events | Read | list and retrieve `payment_intent.succeeded` |
| Webhook Endpoints | Read | match `WEBHOOK_URL` when more than one endpoint is enabled |

Leave Webhook Endpoints Write unset. That permission can register another endpoint. Leave every other resource at None. A run accepts `sk_test_` and `rk_test_`. It rejects `sk_live_` and `rk_live_` before any check.

`POST /payments` on this app also creates a test PaymentIntent (`pm_card_visa`, redirects disabled) when `STRIPE_API_KEY` is set. The canary does not call that route. It creates the PaymentIntent itself.

## What a run proves

`uv run payment-canary run` with `STATE_URL` set and no separate replay URL:

1. Creates and confirms a test PaymentIntent.
2. Polls `GET {STATE_URL}?provider=stripe&ref=pi_...` until Stripe's delivery is stored (`deliveries` at least 1 and `applied` at least 1).
3. POSTs that event once to `WEBHOOK_URL`.
4. Fails unless `applied` is 1. `applied` 2 fails the run. The log line is `STATE_URL applied is 2; expected 1.`

`DEDUP_DISABLED=1` turns dedup off. Each current delivery applies the payment again, including the replay of the same event, so `applied` becomes 2 and the run fails. That is the negative case. Set `DEDUP_DISABLED=0` for the proof. The handler dedups by event id and, for the same status, by PaymentIntent id.

Status follows the event `created` timestamp, not arrival order. A delivery older than the one already stored does not replace that status. A delivery that would replace `succeeded` does not either, even when its `created` timestamp is later. Those deliveries still increment `deliveries`. They do not increment `applied`. `applied` counts business-effect applications only. `DEDUP_DISABLED` does not change that rule. `stripe out-of-order` posts `payment_intent.succeeded` and then an older `payment_intent.created` (`requires_payment_method`). The stored status stays `succeeded`.

`GET /state` requires `Authorization: Bearer <STATE_TOKEN>`. The comparison uses `hmac.compare_digest`. The body is `status`, `deliveries`, `applied`, and `updated_at`.

The lab demo in this repository is a different workflow. It points `STATE_URL` at `http://127.0.0.1:8765/state`, which is where `examples/receiver` listens. It does not use this app.
