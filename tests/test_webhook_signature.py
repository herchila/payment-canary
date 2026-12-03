import stripe

from payment_canary.webhooks import sign_webhook_payload

SECRET = "whsec_test_secret_value_123456"
PAYLOAD = '{"id":"evt_test_123","object":"event","type":"payment_intent.succeeded"}'
TIMESTAMP = 1_700_000_000


def test_signature_matches_stripe_reference() -> None:
    header = sign_webhook_payload(PAYLOAD, SECRET, TIMESTAMP)
    assert header.startswith(f"t={TIMESTAMP},v1=")
    assert SECRET not in header
    assert stripe.WebhookSignature.verify_header(PAYLOAD, header, SECRET, tolerance=None)
    assert header == stripe.WebhookSignature.generate_signature_header(
        PAYLOAD,
        SECRET,
        timestamp=TIMESTAMP,
    )


def test_tampered_payload_does_not_verify() -> None:
    header = sign_webhook_payload(PAYLOAD, SECRET, TIMESTAMP)
    with_stripe = stripe.WebhookSignature.verify_header
    try:
        with_stripe(PAYLOAD + " ", header, SECRET, tolerance=None)
    except stripe.SignatureVerificationError:
        return
    raise AssertionError("tampered payload was accepted")
