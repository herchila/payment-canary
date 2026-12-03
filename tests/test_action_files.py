from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_ci_actions_run_on_node_24_generations() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    action = (ROOT / "action.yml").read_text(encoding="utf-8")
    example = (ROOT / "examples/workflows/payment-canary.yml").read_text(encoding="utf-8")
    assert "actions/checkout@v4" not in workflow
    assert "actions/checkout@v5" in workflow
    assert "astral-sh/setup-uv@v5" not in workflow
    assert "astral-sh/setup-uv@v7" in workflow
    assert "astral-sh/setup-uv@v7" in action
    assert 'cron: "*/30 * * * *"' in example
    assert "actions/checkout@v5" in example
    assert "secrets.STRIPE_API_KEY" in example
    assert "sk_test_" not in example
    assert "sk_live_" not in example
    assert "whsec_" not in example
