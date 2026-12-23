"""Optional Slack notification. The webhook URL is never written to the report."""

from collections.abc import Mapping, Sequence

import httpx

from payment_canary.models import CheckResult
from payment_canary.reporting import render_markdown

_SLACK_NAME = "slack"


def deliver_slack(
    results: Sequence[CheckResult],
    env: Mapping[str, str],
    *,
    timeout_seconds: float,
    banner: str = "",
) -> CheckResult | None:
    """POST a short summary when `SLACK_WEBHOOK_URL` is set. Otherwise do nothing."""
    url = env.get("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return None
    if not url.startswith("https://") or " " in url:
        return CheckResult(
            name=_SLACK_NAME,
            ok=False,
            detail="SLACK_WEBHOOK_URL must be an https URL.",
            duration_seconds=0.0,
        )
    text = _short_text(results, banner=banner)
    try:
        response = httpx.post(
            url,
            json={"text": text},
            headers={"Content-Type": "application/json", "User-Agent": "payment-canary"},
            timeout=timeout_seconds,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        return CheckResult(
            name=_SLACK_NAME,
            ok=False,
            detail=f"Slack summary was not delivered: {_public(exc, url)}",
            duration_seconds=0.0,
        )
    if response.status_code < 200 or response.status_code >= 300:
        return CheckResult(
            name=_SLACK_NAME,
            ok=False,
            detail=f"Slack summary was not delivered: HTTP {response.status_code}.",
            duration_seconds=0.0,
        )
    return CheckResult(
        name=_SLACK_NAME,
        ok=True,
        detail="Posted a short summary to Slack.",
        duration_seconds=0.0,
    )


def _short_text(results: Sequence[CheckResult], *, banner: str = "") -> str:
    report = render_markdown(results, banner=banner)
    summary = ""
    for line in report.splitlines():
        if line.startswith("**") and line.endswith("**"):
            summary = line.strip("*")
    lines = ["payment-canary: " + (summary or "no summary")]
    if banner:
        lines.append(banner)
    for result in results:
        detail = " ".join(result.detail.split())
        lines.append(f"{result.status} {result.name}: {detail[:180]}")
    return "\n".join(lines)[:3000]


def _public(exc: BaseException, url: str) -> str:
    message = " ".join(str(exc).split()).replace(url, "[redacted]")
    return message[:200]
