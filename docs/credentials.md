# Credentials

Use test keys only. See also [SECURITY.md](../SECURITY.md).

## Stripe

Use a Stripe test key (`sk_test_` or `rk_test_`) for anything that creates a Stripe payment. `sk_live_` and `rk_live_` are rejected before that call.

`stripe failed-deliveries` and `stripe drift` only read. They accept `rk_live_`, `rk_test_`, and `sk_test_`, and still reject `sk_live_`. Prefer a test key for the whole workflow. A restricted key (`rk_test_`) is enough when it can create a test PaymentIntent and read events and webhook endpoints.

## Mercado Pago

Mercado Pago's Checkout API credentials page says the test access token starts with `APP_USR`. Production credentials use the same prefix, so the prefix cannot tell a test token from a production token. `TEST-` is a legacy test token.

Before creating a payment, this canary accepts `TEST-`, or `APP_USR-` only after `GET https://api.mercadopago.com/users/me` returns `tags` containing `test_user`. Any other token, and an `APP_USR-` account that is not a test user, is rejected before `POST /v1/card_tokens` and `POST /v1/orders`. The token is not logged. The order is charged in the account currency.

Payments for a confirmed test user can come back with `live_mode` true. That value is accepted only after the `test_user` tag was confirmed. A `TEST-` token is not confirmed that way, so `live_mode` true still fails.

`mp reconcile`, and `mp replay` when both `MP_PAYMENT_ID` and `MP_EXTERNAL_REFERENCE` are already set, accept `TEST-` or `APP_USR-` because they do not create a payment. Reconcile calls `/users/me` for an `APP_USR-` token and accepts `live_mode` true only when that call confirms `test_user`. Otherwise `live_mode` true still fails. An empty 24-hour window does not prove the token is a test token. Do not point `MP_PAYMENT_ID` at a production payment: that replay path does not ask Mercado Pago whether the id is live.

The composite action's `run` command includes `mp roundtrip` whenever `MP_ACCESS_TOKEN` is set. An `APP_USR-` token that is not a confirmed test user fails that check before a payment is created. `run` cannot skip the round trip.

## One account per provider

Use one test account per provider, with a single webhook endpoint aimed at the URL the canary calls. A second enabled endpoint makes the Stripe account-wide pending count ambiguous, and extra Mercado Pago payments in the last 24 hours are part of reconcile. Details: [webhook-deliveries.md](webhook-deliveries.md).
