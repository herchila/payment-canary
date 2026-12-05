# Webhook delivery counting

`pending_webhooks` counts every endpoint on the Stripe account, including Connect or app endpoints that do not appear when you list webhook endpoints. Run the canary on a test account whose only endpoint is the receiver.

If `WEBHOOK_URL` matches exactly one enabled endpoint and another enabled endpoint exists, the round trip does not treat `pending_webhooks == 0` as success. It reads `webhook_deliveries` on the event (requested with `expand[]=webhook_deliveries`). Each row has `webhook_endpoint` and `status` (`succeeded`, `pending`, or `failed`). Success is that endpoint's status `succeeded`, even when other endpoints are still pending. If those rows are absent, the check fails instead of guessing from the account-wide count. Stripe's documented Event object does not include per-endpoint delivery rows; Workbench shows them. The canary reads the rows when the API returns them.

Use one test account per provider, with a single webhook endpoint aimed at the URL the canary calls. A second enabled endpoint makes the Stripe account-wide pending count ambiguous, and extra Mercado Pago payments in the last 24 hours are part of reconcile.
