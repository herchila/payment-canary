# Security

payment-canary creates test payments and sends webhook traffic at a URL you configure. Use test keys only.

## Supported versions

| Version | Supported |
| --- | --- |
| 0.3.x | yes |
| 0.2.x | yes |
| 0.1.x | yes |

`v0` tracks compatible 0.x releases. `v0.1.0` is published and covers 0.1.0. Pin `@v0.3.0` for 0.3.0. See [docs/release-v0.1.0.md](docs/release-v0.1.0.md). A breaking change to the `STATE_URL` contract or to the action inputs is a new major version, outside 0.x.

## Reporting a vulnerability

Report a vulnerability in private through GitHub Security Advisories:

https://github.com/herchila/payment-canary/security/advisories/new

Do not open a public issue. Do not include keys, webhook secrets, or `STATE_TOKEN`. Name the version (tag or commit) and the impact.

People who are not collaborators can submit that report when the repository is public and private vulnerability reporting is enabled. GitHub documents the form in [Privately reporting a security vulnerability](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately). Maintainers with access use the advisories page above.

## Test keys only

- A run accepts `sk_test_` and `rk_test_`. It rejects `sk_live_` and `rk_live_` before any check, including the read-only checks. The error does not include the key.
- Mercado Pago payment creation accepts `TEST-`, or `APP_USR-` only when `GET /users/me` tags include `test_user`. Any other `APP_USR-` is rejected before `POST /v1/orders`. The token is not logged. `live_mode` true is accepted only after that confirmation. See [docs/credentials.md](docs/credentials.md).
- Do not put live provider secrets in the canary workflow, the lab receiver, or CI. The smoke job uses a fake `whsec_` value and does not call Stripe.
- `STATE_TOKEN` and webhook secrets are sent as headers and are not written to the report. Treat them as secrets anyway.
- Each `run` creates a test payment and posts a duplicate event. Point it at staging, or at production only while the provider is in test mode.
