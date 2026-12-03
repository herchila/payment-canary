"""Resultado de un check. Lo consumen el runner y el renderer."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    duration_seconds: float

    @property
    def status(self) -> str:
        return "ok" if self.ok else "fail"
