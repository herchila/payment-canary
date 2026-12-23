# CI and the lab demo

## Lab demo

[`.github/workflows/payment-canary.yml`](../.github/workflows/payment-canary.yml) is a demo. It runs on `workflow_dispatch` only. The `canary` job uses GitHub Environment **`sandbox`**, so `STRIPE_API_KEY`, `STRIPE_WEBHOOK_SECRET`, and `WEBHOOK_URL` must be configured on that environment. Optional secrets on the same environment include `STATE_TOKEN`, `SLACK_WEBHOOK_URL`, and the Mercado Pago secrets.

That workflow starts [`examples/receiver`](../examples/receiver/app.py) on `127.0.0.1:8765` through [`.github/actions/start-receiver`](../.github/actions/start-receiver/action.yml) and points `REPLAY_WEBHOOK_URL` and `STATE_URL` at it. The receiver is a reference implementation. It is not for production. The round trip still uses the public `WEBHOOK_URL`, because Stripe has to reach that host. Replay posts the round-trip event to the local receiver twice. On a fresh ref that is deliveries +2 and applied +1, which is ok. Out-of-order posts there too and reads the final status. No extra secret is required. If `STATE_TOKEN` is set on `sandbox`, the receiver and the canary both use it. `STATE_URL` from the environment is not used by this workflow. If the job does not succeed, [`.github/actions/receiver-log`](../.github/actions/receiver-log/action.yml) prints the receiver log without the webhook secret.

Do not copy this workflow into an application. The real path is your webhook URL and your `STATE_URL`: [guide-real-app-mercadopago.md](guide-real-app-mercadopago.md) and [`examples/consumer-workflow.yml`](../examples/consumer-workflow.yml).

## CI

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on every pull request and every push, including `main`.

| Job | What it does |
| --- | --- |
| `check` | `ruff check`, `ruff format --check`, and `pytest`. |
| `check-actionlint` | shellcheck 0.12.0 and actionlint 1.7.12 on every workflow under `.github/workflows/` and `examples/workflows/`. |
| `check-smoke` | Starts the lab receiver, runs the composite action with `command: self-test` and a dummy `whsec_` value, and asserts `stripe.replay` and `stripe.out_of_order` are `ok`. It also requires the report to contain `applied increased by 0`, the sentence printed when the replay does not apply the event again. Removing the pre-delivery makes that sentence `applied increased by 1`, and the job fails. |
| `check-smoke-dedup-off` | Starts the same receiver with `RECEIVER_DEDUP=0`. Self-test delivers one `succeeded` event, then the replay applies that effect twice more. `status` stays `succeeded` and `applied` increases by 2, so `stripe.replay` fails. That failure is the expected result. On failure it prints the receiver log. |

`check-smoke` does not use GitHub secrets and does not call Stripe, so it does not cover the round trip, failed deliveries, drift, or Mercado Pago. Mercado Pago verdicts in CI are unit-tested with mocks and do not call the network. On 2026-12-14, locally, against a real app with Mercado Pago sandbox, `mp roundtrip`, `mp replay`, and `mp reconcile` were ok, and replay failed when the app applied the same payment twice. The webhook was delivered by the canary's signed POST, not by Mercado Pago. Applied was counted in the app's canary recorder, not fulfillment (unverified).

`examples/consumer-workflow.yml` is included in that actionlint run. actionlint 1.7.12 checks the workflow syntax and does not download actions outside its built-in popular-actions list, so it does not resolve `herchila/payment-canary@v0` at lint time. A unit test checks that the file names `herchila/payment-canary@v0` and does not contain key material. Consumer workflows resolve the published tags `v0` and `v0.3.1` when GitHub Actions runs them. `v0` points at `v0.3.1`. Pin `@v0.3.1` to freeze that release.

[`examples/workflows/payment-canary.yml`](../examples/workflows/payment-canary.yml) is a separate in-repo example with a 30-minute schedule (`*/30 * * * *`) that uses `./` after checkout. CI lints that file and does not run it. Another repository should use the consumer workflow, not this one.

Mark `check`, `check-actionlint`, and `check-smoke` as required status checks if those jobs should block a merge. This repository does not change branch protection.
