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
    assert "secrets.MP_ACCESS_TOKEN" in example
    assert "secrets.MP_WEBHOOK_SECRET" in example
    assert "secrets.MP_WEBHOOK_URL" in example
    assert "sk_test_" not in example
    assert "sk_live_" not in example
    assert "whsec_" not in example
    assert "APP_USR-" not in example
    assert "TEST-" not in example
    mp_input = action.split("mp-access-token:", 1)[1].split("mp-webhook-secret:", 1)[0]
    assert "required: false" in mp_input
    assert 'default: ""' in mp_input
    assert "MP_ACCESS_TOKEN: ${{ inputs.mp-access-token }}" in action
    assert "STATE_TOKEN: ${{ inputs.state-token }}" in action
    deployed = (ROOT / ".github/workflows/payment-canary.yml").read_text(encoding="utf-8")
    setup_uv = deployed.index("astral-sh/setup-uv@v7")
    receiver_start = deployed.index("Start the local reference receiver")
    assert setup_uv < receiver_start
    assert "nohup uv run uvicorn" in deployed
    assert "secrets.STATE_TOKEN" in deployed
    assert "environment: sandbox" in deployed
    assert "http://127.0.0.1:8765/stripe/webhook" in deployed
    assert "http://127.0.0.1:8765/state" in deployed
    assert "secrets.WEBHOOK_URL" in deployed
    assert "REPLAY_WEBHOOK_URL: ${{ inputs.replay-webhook-url }}" in action
