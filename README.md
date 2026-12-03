# payment-canary

Canario de pagos para CI. Esta versión corre un round-trip de Stripe en modo test: crea y confirma un PaymentIntent con `pm_card_visa`, busca el evento `payment_intent.succeeded` y espera a que `pending_webhooks` llegue a 0.

No hay servidor ni base de datos. La configuración entra por variables de entorno.

## Requisitos

- Python 3.12
- [uv](https://docs.astral.sh/uv/)

## Uso local

```bash
uv sync --locked --all-groups
export STRIPE_API_KEY=sk_test_reemplazar
uv run payment-canary stripe roundtrip
uv run payment-canary run
```

`stripe roundtrip` corre solo ese check. `run` corre todos los checks disponibles (hoy es el mismo).

Usá una clave de test (`sk_test_` o `rk_test_`). Si la clave es `sk_live_` o `rk_live_`, el comando termina con código distinto de 0 y no llama a Stripe.

## Variables de entorno

| Variable | Default | Descripción |
| --- | --- | --- |
| `STRIPE_API_KEY` | — | Clave de test. Obligatoria para crear pagos. |
| `PAYMENT_CANARY_AMOUNT` | `50` | Importe en la unidad mínima de la moneda. Entero entre 1 y 2000. |
| `PAYMENT_CANARY_CURRENCY` | `usd` | Código ISO 4217 de 3 letras, en minúsculas. |
| `PAYMENT_CANARY_TIMEOUT_SECONDS` | `60` | Tiempo máximo de polling del evento y de `pending_webhooks`. |
| `PAYMENT_CANARY_POLL_INTERVAL_SECONDS` | `2` | Espera entre consultas. |
| `PAYMENT_CANARY_HTTP_TIMEOUT_SECONDS` | `20` | Timeout de cada request HTTP. |

## Salida

Si `GITHUB_STEP_SUMMARY` está definida, el reporte markdown se agrega a ese archivo. Si no, se imprime por stdout. El proceso termina con código distinto de 0 cuando algún check falla o el reporte no se puede escribir.

## Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Los tests no usan la red: mockean la API de Stripe con respx.

## Licencia

MIT. Copyright (c) 2026 Hernán Chilabert.
