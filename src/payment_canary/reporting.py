"""Reporte markdown del canario."""

from collections.abc import Mapping, Sequence
from typing import TextIO

from payment_canary.models import CheckResult


def render_markdown(results: Sequence[CheckResult]) -> str:
    lines = [
        "# payment-canary",
        "",
        "| Check | Estado | Duración | Detalle |",
        "| --- | --- | --- | --- |",
    ]
    if not results:
        lines.append("| — | fail | 0.00s | No se ejecutó ningún check. |")
    for result in results:
        lines.append(
            "| {name} | {status} | {duration} | {detail} |".format(
                name=_cell(result.name),
                status=result.status,
                duration=f"{result.duration_seconds:.2f}s",
                detail=_cell(result.detail),
            )
        )
    ok = sum(1 for result in results if result.ok)
    failed = len(results) - ok
    lines.extend(["", f"**{ok} ok, {failed} fail**", ""])
    return "\n".join(lines)


def emit_report(markdown: str, *, env: Mapping[str, str], stdout: TextIO) -> None:
    """Escribe el reporte en GITHUB_STEP_SUMMARY o, si no está definida, en stdout."""
    path = env.get("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        stdout.write(markdown)
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(markdown)


def _cell(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace("|", "\\|")
