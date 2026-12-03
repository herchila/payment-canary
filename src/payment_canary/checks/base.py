"""Check contract. New checks implement `run` and return a `CheckResult`."""

from typing import Protocol

from payment_canary.models import CheckResult


class Check(Protocol):
    name: str

    def run(self) -> CheckResult:
        """Run the check. Expected failures are carried inside `CheckResult`."""


class CheckFailure(Exception):
    """Expected failure. The message is the detail shown in the report."""


class CheckUnverified(Exception):
    """The check ran, but the outcome is not verified. This is not a failure."""
