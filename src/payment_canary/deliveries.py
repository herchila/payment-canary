"""Decide whether one webhook endpoint received an event.

`pending_webhooks` counts every endpoint on the account, including Connect and
app endpoints that do not appear in the account's endpoint list. When
`WEBHOOK_URL` matches one enabled endpoint and another enabled endpoint exists,
the round trip reads `webhook_deliveries` on the event instead of that count.
Each row is `{"webhook_endpoint": "we_...", "status": "succeeded"|"pending"|"failed"}`.
Stripe's documented Event object does not include those rows. The canary asks
for them with `expand[]=webhook_deliveries` and, when they are absent, fails
rather than treating another endpoint's backlog as this receiver's result.
"""

from typing import Any
from urllib.parse import urlsplit, urlunsplit

_STATUSES = frozenset({"succeeded", "pending", "failed"})


def same_webhook_url(left: str, right: str) -> bool:
    return _canonical_url(left) == _canonical_url(right)


def endpoint_delivery_status(event: Any, endpoint_id: str) -> str | None:
    """Return the status for `endpoint_id`.

    `None` means the event did not include delivery rows at all.
    `"missing"` means rows were present but not for this endpoint.
    """
    rows = _delivery_rows(event)
    if rows is None:
        return None
    for row in rows:
        mapping = _as_mapping(row)
        if mapping is None:
            continue
        identity = mapping.get("webhook_endpoint") or mapping.get("endpoint")
        status = mapping.get("status")
        if identity == endpoint_id and isinstance(status, str) and status in _STATUSES:
            return status
    return "missing"


def _as_mapping(row: Any) -> dict[str, Any] | None:
    if isinstance(row, dict):
        return row
    if hasattr(row, "to_dict"):
        data = row.to_dict()
        if isinstance(data, dict):
            return data
    return None


def _delivery_rows(event: Any) -> list[Any] | None:
    raw = getattr(event, "webhook_deliveries", None)
    if raw is None and hasattr(event, "get"):
        try:
            raw = event.get("webhook_deliveries")
        except AttributeError:
            raw = None
    if raw is None and hasattr(event, "to_dict"):
        raw = event.to_dict().get("webhook_deliveries")
    if raw is None:
        return None
    if isinstance(raw, list):
        return list(raw)
    data = getattr(raw, "data", None)
    if isinstance(data, list):
        return list(data)
    return None


def _canonical_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, parsed.query, ""))
