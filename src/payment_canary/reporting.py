"""Markdown and plain-text reports for the canary."""

from collections.abc import Mapping, Sequence
from typing import TextIO

from payment_canary.models import CheckResult


def render_log(results: Sequence[CheckResult], *, banner: str = "") -> str:
    """Plain-text report for job logs. Status words match the markdown table."""
    lines = ["payment-canary report", ""]
    if banner:
        lines.extend([banner, ""])
    if not results:
        lines.extend(["checks: fail — No checks ran.", "", "Summary: 0 ok, 1 fail, 0 not tested"])
        return "\n".join(lines) + "\n"
    for result in results:
        status = result.status
        reason = _one_line(result.detail)
        lines.append(f"{result.name}: {status} — {reason}")
        if status == "fail":
            lines.append(f"  error: {reason}")
    lines.extend(["", f"Summary: {_format_summary(results)}", ""])
    return "\n".join(lines) + "\n"


def render_markdown(results: Sequence[CheckResult], *, banner: str = "") -> str:
    lines = [
        "# payment-canary",
        "",
    ]
    if banner:
        lines.extend([banner, ""])
    lines.extend(
        [
            "| Check | Status | Duration | Detail |",
            "| --- | --- | --- | --- |",
        ]
    )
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
    lines.extend(["", f"**{_format_summary(results)}**", ""])
    return "\n".join(lines)


def emit_report(
    results: Sequence[CheckResult],
    *,
    env: Mapping[str, str],
    stdout: TextIO,
    banner: str = "",
) -> None:
    """Write the plain-text report to stdout and append markdown to GITHUB_STEP_SUMMARY."""
    stdout.write(render_log(results, banner=banner))
    path = env.get("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(render_markdown(results, banner=banner))


def _one_line(detail: str) -> str:
    return " ".join(detail.split())


def _format_summary(results: Sequence[CheckResult]) -> str:
    """`ok` and `fail`, plus `not tested` (skipped and unverified combined)."""
    ok, failed, skipped, unverified = _counts(results)
    not_tested = skipped + unverified
    summary = f"{ok} ok, {failed} fail, {not_tested} not tested"
    listed: list[str] = []
    if skipped:
        listed.append(f"{skipped} skipped")
    if unverified:
        listed.append(f"{unverified} unverified")
    if listed:
        summary += f" ({', '.join(listed)})"
    return summary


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
