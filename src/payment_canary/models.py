"""Check result consumed by the runner and the renderer."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    duration_seconds: float
    skipped: bool = False
    unverified: bool = False

    @property
    def status(self) -> str:
        if self.skipped:
            return "skipped"
        if self.unverified:
            return "unverified"
        return "ok" if self.ok else "fail"
