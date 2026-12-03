from payment_canary.models import CheckResult
from payment_canary.reporting import emit_report, render_markdown


def test_render_marks_ok_and_fail_and_escapes_the_table() -> None:
    markdown = render_markdown(
        [
            CheckResult("stripe.roundtrip", True, "PaymentIntent pi_1 succeeded", 1.234),
            CheckResult("otro", False, "falló | así\ny sigue", 0.4),
        ]
    )
    assert "| stripe.roundtrip | ok | 1.23s | PaymentIntent pi_1 succeeded |" in markdown
    assert "| otro | fail | 0.40s | falló \\| así y sigue |" in markdown
    assert "**1 ok, 1 fail**" in markdown
    assert "\ny sigue" not in markdown


def test_render_empty() -> None:
    markdown = render_markdown([])
    assert "No se ejecutó ningún check." in markdown
    assert "**0 ok, 0 fail**" in markdown


def test_emit_writes_stdout_when_summary_is_unset() -> None:
    output = _Buffer()
    emit_report("# payment-canary\n", env={}, stdout=output)
    assert output.getvalue() == "# payment-canary\n"


def test_emit_appends_to_summary_and_skips_stdout(tmp_path) -> None:
    path = tmp_path / "summary.md"
    path.write_text("previo\n", encoding="utf-8")
    output = _Buffer()
    emit_report("reporte\n", env={"GITHUB_STEP_SUMMARY": str(path)}, stdout=output)
    assert output.getvalue() == ""
    assert path.read_text(encoding="utf-8") == "previo\nreporte\n"


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)
