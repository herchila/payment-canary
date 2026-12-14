# Security

payment-canary creates test payments and sends webhook traffic at a URL you configure. Use test keys only.

## Reporting a vulnerability

Open a private GitHub security advisory:

https://github.com/herchila/payment-canary/security/advisories/new

Do not file a public issue for a vulnerability, and do not include keys, webhook secrets, or `STATE_TOKEN` in the report. Describe the version (tag or commit) and the impact.

Private vulnerability reporting is available once this repository is public. Until then, contact the maintainer through the same private channel you already use for this project.

## Supported versions

| Version | Supported |
| --- | --- |
| `v0` (0.1.x), once tag `v0.1.0` exists and `v0` points at it | yes |
| Older commits on `main` before that tag | no |
| Anything that changes the `STATE_URL` contract or the action inputs in a breaking way | only under a new major tag |

No release tag exists yet. [docs/release-v0.1.0.md](docs/release-v0.1.0.md) is the note for the first tag. This repository does not create that tag by itself.

## Test keys only

- Stripe calls that create a payment accept `sk_test_` and `rk_test_`. They reject `sk_live_` and `rk_live_` before the request is sent.
- `stripe failed-deliveries` and `stripe drift` only read. They still reject `sk_live_`. Prefer a test key for those too.
- Mercado Pago payment creation accepts `TEST-`, or `APP_USR-` only when `GET /users/me` tags include `test_user`. Any other `APP_USR-` is rejected before `POST /v1/orders`. The token is not logged. `live_mode` true is accepted only after that confirmation. See [docs/credentials.md](docs/credentials.md).
- Do not put live provider secrets in the canary workflow, the lab receiver, or CI. The smoke job uses a fake `whsec_` value and does not call Stripe.
- `STATE_TOKEN` and webhook secrets are sent as headers and are not written to the report. Treat them as secrets anyway.
- Each `run` creates a test payment and posts a duplicate event. Point it at staging, or at production only while the provider is in test mode.
