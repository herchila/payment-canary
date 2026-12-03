"""Markdown report for the canary."""

from collections.abc import Mapping, Sequence
from typing import TextIO

from payment_canary.models import CheckResult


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


def emit_report(markdown: str, *, env: Mapping[str, str], stdout: TextIO) -> None:
    """Append the report to GITHUB_STEP_SUMMARY, or write it to stdout when unset."""
    path = env.get("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        stdout.write(markdown)
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(markdown)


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
