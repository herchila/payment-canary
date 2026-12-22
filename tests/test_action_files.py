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
    stripe_input = action.split("stripe-api-key:", 1)[1].split("webhook-url:", 1)[0]
    assert "required: false" in stripe_input
    assert 'default: ""' in stripe_input
    assert "required: true" not in action
    mp_input = action.split("mp-access-token:", 1)[1].split("mp-webhook-secret:", 1)[0]
    assert "required: false" in mp_input
    assert 'default: ""' in mp_input
    assert "MP_ACCESS_TOKEN: ${{ inputs.mp-access-token }}" in action
    assert "PAYMENT_CANARY_MP_AMOUNT: ${{ inputs.mp-amount }}" in action
    assert "STATE_TOKEN: ${{ inputs.state-token }}" in action
    deployed = (ROOT / ".github/workflows/payment-canary.yml").read_text(encoding="utf-8")
    start_action = (ROOT / ".github/actions/start-receiver/action.yml").read_text(encoding="utf-8")
    log_action = (ROOT / ".github/actions/receiver-log/action.yml").read_text(encoding="utf-8")
    assert "uses: ./.github/actions/start-receiver" in deployed
    assert "uses: ./.github/actions/start-receiver" in workflow
    assert "uses: ./.github/actions/receiver-log" in deployed
    assert "uses: ./.github/actions/receiver-log" in workflow
    assert "astral-sh/setup-uv@v7" in start_action
    assert "setsid nohup uv run uvicorn" in start_action
    assert "receiver started" in log_action
    assert "uv sync" not in deployed
    smoke = workflow.split("check-smoke:", 1)[1]
    assert "uv sync" not in smoke
    assert "command: self-test" in smoke
    assert 'grep -F "applied increased by 0"' in smoke
    assert "check-actionlint:" in workflow
    assert "actionlint_version=1.7.12" in workflow
    assert "shellcheck_version=0.12.0" in workflow
    assert "examples/workflows/*.yml" in workflow
    assert "examples/consumer-workflow.yml" in workflow
    assert "secrets.STATE_TOKEN" in deployed
    assert "environment: sandbox" in deployed
    assert "http://127.0.0.1:8765/stripe/webhook" in deployed
    assert "http://127.0.0.1:8765/state" in deployed
    assert "secrets.WEBHOOK_URL" in deployed
    assert "REPLAY_WEBHOOK_URL: ${{ inputs.replay-webhook-url }}" in action
    assert "PAYMENT_CANARY_COMMAND: ${{ inputs.command }}" in action
    assert "PAYMENT_CANARY_OFFLINE:" not in action
    assert "self-test)" in action
    assert "working-directory: ${{ github.action_path }}" in action
    assert "UV_PROJECT_ENVIRONMENT: ${{ runner.temp }}/payment-canary-venv" in action
    consumer = (ROOT / "examples/consumer-workflow.yml").read_text(encoding="utf-8")
    assert "uses: herchila/payment-canary@v0" in consumer
    assert "actions/checkout" not in consumer
    assert "stripe-api-key: ${{ secrets.STRIPE_API_KEY }}" in consumer
    assert "state-url: ${{ secrets.STATE_URL }}" in consumer
    assert "mp-access-token: ${{ secrets.MP_ACCESS_TOKEN }}" in consumer
    assert "sk_test_" not in consumer
    assert "sk_live_" not in consumer
    assert "whsec_" not in consumer
    assert "APP_USR-" not in consumer
    assert "TEST-" not in consumer
