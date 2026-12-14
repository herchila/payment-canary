# Mercado Pago

Mercado Pago checks run only when `MP_ACCESS_TOKEN` is set. An empty token leaves them out of the report. Creating a payment accepts a legacy `TEST-` token, or an `APP_USR-` token only after `GET /users/me` reports `test_user`. See [credentials](credentials.md).

Set `MP_ACCESS_TOKEN` to a sandbox token (`TEST-`, or `APP_USR-` for a confirmed test user), `MP_WEBHOOK_URL` to the public webhook, `MP_WEBHOOK_SECRET` to the application's webhook secret, and `STATE_URL` to your state endpoint. Then:

```bash
uv run payment-canary mp roundtrip
uv run payment-canary mp replay
uv run payment-canary mp reconcile
```

- `mp roundtrip` creates one approved test payment with a unique `external_reference`.
- `mp replay` builds a payment notification, signs it, and POSTs that same notification twice.
- `mp reconcile` searches payments created in the last 24 hours and compares each `external_reference` with `STATE_URL`.

`STATE_URL` is queried with `provider=mercadopago` and `ref` equal to the payment's `external_reference` (the value this canary generates, shaped `payment-canary-<hex>`). That is not the Mercado Pago payment id. The notification's `data.id` is the payment id, and the signature covers that id. Replay reads `STATE_URL` before the two posts and again after them. `applied` counts business-effect applications, so a second fulfillment of an already-approved payment increments it. It is ok when deliveries increased by at least 2, applied increased by at most 1, and applied afterwards is at least 1. Replaying an event the app already applied is ok. A 404 before the posts counts as 0 and 0. Those Mercado Pago verdicts are unit-tested with mocks. On 2026-12-14 a local run against a real app, using Mercado Pago sandbox credentials, had `mp replay` ok on a healthy app and fail when the app applied the same payment twice. The webhook was delivered by the canary's signed POST, not by Mercado Pago. The app counted `applied` in its canary recorder, not in order fulfillment (unverified). Reconcile loads every payment returned for the last 24 hours and requires `applied` greater than 0 and `status` equal to the payment's Mercado Pago `status` (for a round-trip payment, `approved` on the Payments search). A non-2xx response, `applied` 0, or a different status fails the check. Without `STATE_URL`, replay is `unverified` and reconcile is `skipped`.

For a real application, follow [guide-real-app-mercadopago.md](guide-real-app-mercadopago.md). Do not point `MP_WEBHOOK_URL` at `examples/receiver`. That process speaks Stripe only.

## Webhook signature

`mp replay` POSTs the same JSON body twice to `MP_WEBHOOK_URL` with the same headers:

- `x-request-id`: one id for both deliveries
- `x-signature`: `ts=<unix seconds>,v1=<hex hmac-sha256>`
- query `data.id`: the payment id

The HMAC key is `MP_WEBHOOK_SECRET`. The signed manifest, without a trailing newline, is:

```text
id:<data.id>;request-id:<x-request-id>;ts:<ts>;
```

If `data.id` contains letters, it is lowercased in the manifest, the query string, and the JSON body. A numeric id is left unchanged. Both responses must be 2xx. Redirects are not followed.

The round trip creates an order with `POST /v1/orders` (Checkout Pro test tokens receive HTTP 401 from `POST /v1/payments`). The amount is the configured integer in the account's major units (`50` is `"50.00"`). The 2026-12-14 sandbox account used ARS; the body does not send a currency. The card is Mercado Pago's published test card with cardholder name `APRO`. Card-token and order requests send `X-Idempotency-Key`. An `APP_USR-` token is used only after `GET /users/me` tags include `test_user`; otherwise the check stops before any POST. `live_mode` true is accepted only after that confirmation. A legacy `TEST-` token is not confirmed that way, so `live_mode` true still fails. A successful order is `processed` / `accredited`.
