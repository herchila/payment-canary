# Credentials

Use test keys only. See also [SECURITY.md](../SECURITY.md).

## Stripe

Use a Stripe test key (`sk_test_` or `rk_test_`) for anything that creates a Stripe payment. `sk_live_` and `rk_live_` are rejected before that call.

`stripe failed-deliveries` and `stripe drift` only read. They accept `rk_live_`, `rk_test_`, and `sk_test_`, and still reject `sk_live_`. Prefer a test key for the whole workflow. A restricted key (`rk_test_`) is enough when it can create a test PaymentIntent and read events and webhook endpoints.

## Mercado Pago

Mercado Pago's Checkout API credentials page says the test access token for those integrations starts with `APP_USR`. Production credentials use the same prefix, so a string that starts with `APP_USR-` might be a test token or a production token. The Payments API documents a separate `TEST-` access token that is valid for test charges.

This canary will not create a payment unless the token starts with `TEST-`. `APP_USR-` is rejected before `POST /v1/card_tokens` and `POST /v1/payments`. There is no call that can prove an `APP_USR-` token is a test token without risking a real charge, so those tokens cannot run `mp roundtrip`.

`mp reconcile`, and `mp replay` when both `MP_PAYMENT_ID` and `MP_EXTERNAL_REFERENCE` are already set, accept `TEST-` or `APP_USR-` because they do not create a payment. Search still fails if any returned payment has `live_mode` true. An empty 24-hour window does not prove the token is a test token. Do not point `MP_PAYMENT_ID` at a production payment: that replay path does not ask Mercado Pago whether the id is live.

The composite action's `run` command includes `mp roundtrip` whenever `MP_ACCESS_TOKEN` is set. An `APP_USR-` token fails that check before a payment is created. `run` cannot skip the round trip.

## One account per provider

Use one test account per provider, with a single webhook endpoint aimed at the URL the canary calls. A second enabled endpoint makes the Stripe account-wide pending count ambiguous, and extra Mercado Pago payments in the last 24 hours are part of reconcile. Details: [webhook-deliveries.md](webhook-deliveries.md).
