"""Markdown and plain-text reports for the canary."""

from collections.abc import Mapping, Sequence
from typing import TextIO

from payment_canary.models import CheckResult


def render_log(results: Sequence[CheckResult]) -> str:
    """Plain-text report for job logs. Maps ok to pass."""
    lines = ["payment-canary report", ""]
    if not results:
        lines.extend(["checks: fail — No checks ran.", "", "Summary: 0 pass, 1 fail"])
        return "\n".join(lines) + "\n"
    for result in results:
        status = _display_status(result.status)
        reason = _one_line(result.detail)
        lines.append(f"{result.name}: {status} — {reason}")
        if status == "fail":
            lines.append(f"  error: {reason}")
    ok, failed, skipped, unverified = _counts(results)
    summary = f"Summary: {ok} pass, {failed} fail"
    if skipped:
        summary += f", {skipped} skipped"
    if unverified:
        summary += f", {unverified} unverified"
    lines.extend(["", summary, ""])
    return "\n".join(lines) + "\n"


def render_markdown(results: Sequence[CheckResult]) -> str:
    lines = [
        "# payment-canary",
        "",
        "| Check | Status | Duration | Detail |",
        "| --- | --- | --- | --- |",
    ]
    if not results:
        lines.append("| — | fail | 0.00s | No checks ran. |")
    for result in results:
        lines.append(
            "| {name} | {status} | {duration} | {detail} |".format(
                name=_cell(result.name),
                status=result.status,
                duration=f"{result.duration_seconds:.2f}s",
                detail=_cell(result.detail),
            )
        )
    ok, failed, skipped, unverified = _counts(results)
    summary = f"{ok} ok, {failed} fail"
    if skipped:
        summary += f", {skipped} skipped"
    if unverified:
        summary += f", {unverified} unverified"
    lines.extend(["", f"**{summary}**", ""])
    return "\n".join(lines)


def emit_report(
    results: Sequence[CheckResult],
    *,
    env: Mapping[str, str],
    stdout: TextIO,
) -> None:
    """Write the plain-text report to stdout and append markdown to GITHUB_STEP_SUMMARY."""
    stdout.write(render_log(results))
    path = env.get("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(render_markdown(results))


def _display_status(status: str) -> str:
    return "pass" if status == "ok" else status


def _one_line(detail: str) -> str:
    return " ".join(detail.split())


def _counts(results: Sequence[CheckResult]) -> tuple[int, int, int, int]:
    ok = failed = skipped = unverified = 0
    for result in results:
        if result.skipped:
            skipped += 1
        elif result.unverified:
            unverified += 1
        elif result.ok:
            ok += 1
        else:
            failed += 1
    return ok, failed, skipped, unverified


def _cell(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace("|", "\\|")
