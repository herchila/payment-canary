import hashlib
import hmac

from payment_canary.mp_signature import manifest, normalize_data_id, sign_notification


def test_manifest_matches_the_documented_template() -> None:
    secret = "mp-webhook-secret-value"
    request_id = "req-123"
    timestamp = 1700000000
    data_id = "987654321"
    signed = sign_notification(data_id, request_id, timestamp, secret)
    body = f"id:{data_id};request-id:{request_id};ts:{timestamp};"
    assert manifest(data_id, request_id, timestamp) == body
    digest = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    assert signed == f"ts={timestamp},v1={digest}"
    assert secret not in signed


def test_alphanumeric_data_id_is_lowercased() -> None:
    assert normalize_data_id("AbC123") == "abc123"
    assert normalize_data_id("987654") == "987654"
    body = manifest("AbC123", "request-1", 10)
    assert body == "id:abc123;request-id:request-1;ts:10;"
