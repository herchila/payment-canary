"""Ejecuta checks y emite el reporte. El código de salida es 0 solo si todos pasan."""

import os
import sys
import time
from collections.abc import Mapping, Sequence
from typing import TextIO

from payment_canary.checks.base import Check
from payment_canary.checks.registry import build_checks
from payment_canary.clock import Clock
from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.reporting import emit_report, render_markdown


def run_checks(
    settings: Settings,
    checks: Sequence[Check] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    clock: Clock | None = None,
) -> int:
    selected = list(checks) if checks is not None else build_checks(settings, clock=clock)
    results = [_run_one(check) for check in selected]
    if not results:
        results = [
            CheckResult(
                name="checks",
                ok=False,
                detail="No se ejecutó ningún check.",
                duration_seconds=0.0,
            )
        ]
    report = render_markdown(results)
    output = sys.stdout if stdout is None else stdout
    environment = os.environ if env is None else env
    try:
        emit_report(report, env=environment, stdout=output)
    except OSError as exc:
        sys.stderr.write(f"No se pudo escribir el reporte en GITHUB_STEP_SUMMARY: {exc}\n")
        output.write(report)
        return 1
    if any(not result.ok for result in results):
        return 1
    return 0


def _run_one(check: Check) -> CheckResult:
    started = time.monotonic()
    try:
        result = check.run()
    except Exception as exc:
        return CheckResult(
            name=getattr(check, "name", "check"),
            ok=False,
            detail=f"Error inesperado: {type(exc).__name__}: {exc}",
            duration_seconds=max(0.0, time.monotonic() - started),
        )
    if isinstance(result, CheckResult):
        return result
    return CheckResult(
        name=getattr(check, "name", "check"),
        ok=False,
        detail="El check no devolvió un CheckResult.",
        duration_seconds=max(0.0, time.monotonic() - started),
    )
