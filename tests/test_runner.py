import pytest

from payment_canary.config import Settings
from payment_canary.models import CheckResult
from payment_canary.runner import run_checks
from tests.stripe_fixtures import RK_LIVE, SK_LIVE


class _Stub:
    def __init__(self, name: str, ok: bool) -> None:
        self.name = name
        self._ok = ok

    def run(self) -> CheckResult:
        return CheckResult(self.name, self._ok, "detail", 0.2)


class _Boom:
    name = "boom"

    def run(self) -> CheckResult:
        raise RuntimeError("exploded")


def test_exit_code_is_nonzero_when_any_check_fails() -> None:
    output = _Buffer()
    code = run_checks(
        Settings.from_env({}),
        checks=[_Stub("uno", True), _Stub("dos", False)],
        env={},
        stdout=output,
    )
    assert code == 1
    assert "uno: ok —" in output.getvalue()
    assert "dos: fail —" in output.getvalue()
    assert "Summary: 1 ok, 1 fail" in output.getvalue()


def test_exit_code_is_zero_when_every_check_passes() -> None:
    output = _Buffer()
    code = run_checks(
        Settings.from_env({}),
        checks=[_Stub("uno", True)],
        env={},
        stdout=output,
    )
    assert code == 0
    assert "Summary: 1 ok, 0 fail" in output.getvalue()


def test_unexpected_exception_becomes_a_failed_check() -> None:
    output = _Buffer()
    code = run_checks(Settings.from_env({}), checks=[_Boom()], env={}, stdout=output)
    assert code == 1
    assert "Unexpected error: RuntimeError: exploded" in output.getvalue()


def test_skipped_check_does_not_fail_the_process() -> None:
    output = _Buffer()

    class _Skip:
        name = "stripe.out_of_order"

        def run(self) -> CheckResult:
            return CheckResult(
                self.name,
                False,
                "Skipped: STATE_URL is not set.",
                0.0,
                skipped=True,
            )

    code = run_checks(Settings.from_env({}), checks=[_Skip()], env={}, stdout=output)
    assert code == 0
    assert "stripe.out_of_order: skipped —" in output.getvalue()
    assert "1 skipped" in output.getvalue()


@pytest.mark.parametrize("api_key", [SK_LIVE, RK_LIVE, f"Bearer {RK_LIVE}"])
def test_live_key_stops_the_run_before_any_check(api_key: str) -> None:
    output = _Buffer()
    called: list[str] = []

    class _Called:
        name = "stripe.roundtrip"

        def run(self) -> CheckResult:
            called.append(self.name)
            return CheckResult(self.name, True, "should not run", 0.0)

    code = run_checks(
        Settings.from_env({"STRIPE_API_KEY": api_key}),
        checks=[_Called()],
        env={},
        stdout=output,
    )
    text = output.getvalue()
    assert code == 1
    assert called == []
    assert "stripe.key: fail —" in text
    assert "rejected" in text
    assert api_key not in text
    assert RK_LIVE not in text
    assert SK_LIVE not in text


def test_unwritable_summary_fails_the_process(tmp_path) -> None:
    output = _Buffer()
    code = run_checks(
        Settings.from_env({}),
        checks=[_Stub("uno", True)],
        env={"GITHUB_STEP_SUMMARY": str(tmp_path)},
        stdout=output,
    )
    assert code == 1
    assert "uno: ok —" in output.getvalue()


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
