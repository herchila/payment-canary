from payment_canary.models import CheckResult
from payment_canary.reporting import emit_report, render_log, render_markdown


def test_render_marks_ok_and_fail_and_escapes_the_table() -> None:
    markdown = render_markdown(
        [
            CheckResult("stripe.roundtrip", True, "PaymentIntent pi_1 succeeded", 1.234),
            CheckResult("other", False, "failed | like\nthis", 0.4),
        ]
    )
    assert "| stripe.roundtrip | ok | 1.23s | PaymentIntent pi_1 succeeded |" in markdown
    assert "| other | fail | 0.40s | failed \\| like this |" in markdown
    assert "**1 ok, 1 fail, 0 not tested**" in markdown
    assert "\ny sigue" not in markdown


def test_render_empty() -> None:
    markdown = render_markdown([])
    assert "No checks ran." in markdown
    assert "**0 ok, 0 fail, 0 not tested**" in markdown


def test_render_log_uses_ok_and_failure_error_line() -> None:
    log = render_log(
        [
            CheckResult("stripe.roundtrip", True, "PaymentIntent pi_1 succeeded", 1.0),
            CheckResult(
                "stripe.replay",
                False,
                "STATE_URL is unverified",
                0.5,
                unverified=True,
            ),
            CheckResult("config", False, "STRIPE_API_KEY is empty.", 0.0),
        ]
    )
    assert "stripe.roundtrip: ok — PaymentIntent pi_1 succeeded" in log
    assert "stripe.replay: unverified — STATE_URL is unverified" in log
    assert "config: fail — STRIPE_API_KEY is empty." in log
    assert "  error: STRIPE_API_KEY is empty." in log
    assert "Summary: 1 ok, 1 fail, 1 not tested (1 unverified)" in log


def test_emit_writes_log_to_stdout_when_summary_is_unset() -> None:
    output = _Buffer()
    emit_report(
        [CheckResult("stripe.roundtrip", True, "ok", 0.1)],
        env={},
        stdout=output,
    )
    text = output.getvalue()
    assert "stripe.roundtrip: ok — ok" in text
    assert "| stripe.roundtrip |" not in text


def test_emit_writes_log_and_appends_markdown_to_summary(tmp_path) -> None:
    path = tmp_path / "summary.md"
    path.write_text("earlier\n", encoding="utf-8")
    output = _Buffer()
    emit_report(
        [CheckResult("stripe.roundtrip", True, "pi_1", 0.2)],
        env={"GITHUB_STEP_SUMMARY": str(path)},
        stdout=output,
    )
    assert "stripe.roundtrip: ok — pi_1" in output.getvalue()
    summary = path.read_text(encoding="utf-8")
    assert summary.startswith("earlier\n")
    assert "| stripe.roundtrip | ok |" in summary


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
