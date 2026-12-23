"""Run checks and emit the report.

The exit code is 0 when no check fails. Skipped and unverified results are
reported and do not fail the process.
"""

import os
import sys
import time
from collections.abc import Mapping, Sequence
from typing import TextIO

from payment_canary.checks.base import Check
from payment_canary.checks.registry import build_checks
from payment_canary.clock import Clock
from payment_canary.config import Settings
from payment_canary.keys import StripeKeyError, reject_live_stripe_key
from payment_canary.models import CheckResult
from payment_canary.reporting import emit_report, render_log
from payment_canary.slack import deliver_slack


def run_checks(
    settings: Settings,
    checks: Sequence[Check] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    clock: Clock | None = None,
    banner: str = "",
) -> int:
    try:
        reject_live_stripe_key(settings.stripe.api_key)
    except StripeKeyError as exc:
        return _report(
            [
                CheckResult(
                    name="stripe.key",
                    ok=False,
                    detail=str(exc),
                    duration_seconds=0.0,
                )
            ],
            env=env,
            stdout=stdout,
            banner=banner,
        )
    selected = list(checks) if checks is not None else build_checks(settings, clock=clock)
    results = [_run_one(check) for check in selected]
    environment = os.environ if env is None else env
    slack_result = deliver_slack(
        results,
        environment,
        timeout_seconds=settings.stripe.http_timeout_seconds,
        banner=banner,
    )
    if slack_result is not None:
        results.append(slack_result)
    if not results:
        results = [
            CheckResult(
                name="checks",
                ok=False,
                detail="No checks ran.",
                duration_seconds=0.0,
            )
        ]
    return _report(results, env=env, stdout=stdout, banner=banner)


def _report(
    results: Sequence[CheckResult],
    *,
    env: Mapping[str, str] | None,
    stdout: TextIO | None,
    banner: str = "",
) -> int:
    environment = os.environ if env is None else env
    output = sys.stdout if stdout is None else stdout
    try:
        emit_report(results, env=environment, stdout=output, banner=banner)
    except OSError as exc:
        sys.stderr.write(f"Could not write the report to GITHUB_STEP_SUMMARY: {exc}\n")
        output.write(render_log(results, banner=banner))
        return 1
    if any(_is_failure(result) for result in results):
        return 1
    return 0


def _is_failure(result: CheckResult) -> bool:
    return not result.ok and not result.skipped and not result.unverified


def _run_one(check: Check) -> CheckResult:
    started = time.monotonic()
    try:
        result = check.run()
    except Exception as exc:
        return CheckResult(
            name=getattr(check, "name", "check"),
            ok=False,
            detail=f"Unexpected error: {type(exc).__name__}: {exc}",
            duration_seconds=max(0.0, time.monotonic() - started),
        )
    if isinstance(result, CheckResult):
        return result
    return CheckResult(
        name=getattr(check, "name", "check"),
        ok=False,
        detail="The check did not return a CheckResult.",
        duration_seconds=max(0.0, time.monotonic() - started),
    )
