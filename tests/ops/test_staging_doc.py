"""Static checks of the staging runbook and its env template (#427).

Reads repo files only: no Docker, no network. Each check is a pure function over
text that returns a list of problems, shown failing on a crafted bad text before
it is asserted clean on the real file.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "_docs" / "staging.md"
ENV_EXAMPLE = ROOT / ".env.staging.example"
H_TEARDOWN = "## Tear down and roll back"
PROJECT = "-p ytdigest-staging"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _commands(text: str) -> list[str]:
    """Every `docker compose` command in a code fence, continuation lines joined."""
    commands: list[str] = []
    in_fence = False
    pending = ""
    for raw in text.splitlines():
        if raw.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            line = raw.strip()
            if pending or line.startswith("docker compose"):
                pending += " " + line.removesuffix("\\").strip()
                if not line.endswith("\\"):
                    commands.append(" ".join(pending.split()))
                    pending = ""
    return commands


def _section(text: str, header: str) -> str:
    start = text.index(header)
    nxt = re.search(r"^## ", text[start + len(header) :], re.MULTILINE)
    return text[start : start + len(header) + nxt.start()] if nxt else text[start:]


def command_problems(text: str) -> list[str]:
    problems: list[str] = []
    cmds = _commands(text)
    if not cmds:
        problems.append("no docker compose command found")
    teardown = _section(text, H_TEARDOWN) if H_TEARDOWN in text else ""
    for cmd in cmds:
        if PROJECT not in cmd:
            problems.append(f"no explicit {PROJECT}: {cmd}")
        if "-f compose.yml" not in re.findall(r"-f \S+", cmd):
            problems.append(f"no explicit -f compose.yml: {cmd}")
        if "--env-file .env.staging" not in cmd:
            problems.append(f"no --env-file .env.staging: {cmd}")
        if "compose.override.yml" in cmd:
            problems.append(f"dev overlay in a staging command: {cmd}")
        if re.search(r"\sdown\b.*(\s-v\b|--volumes)", cmd) and cmd not in teardown:
            problems.append(f"volume deletion outside the teardown section: {cmd}")
    return problems


def test_checker_flags_a_command_without_project_or_files() -> None:
    bad = "```bash\ndocker compose up -d\n```\n"
    assert len(command_problems(bad)) == 3


def test_checker_flags_a_continuation_line_and_the_dev_overlay() -> None:
    bad = (
        "```bash\ndocker compose -p ytdigest-staging --env-file .env.staging \\\n"
        "  -f compose.yml -f compose.override.yml up -d\n```\n"
    )
    command = (
        "docker compose -p ytdigest-staging --env-file .env.staging "
        "-f compose.yml -f compose.override.yml up -d"
    )
    assert command_problems(bad) == [f"dev overlay in a staging command: {command}"]


def test_checker_flags_volume_deletion_outside_teardown() -> None:
    bad = (
        "## Start\n\n```bash\ndocker compose -p ytdigest-staging --env-file .env.staging "
        "-f compose.yml down -v\n```\n\n" + H_TEARDOWN + "\n\ntext\n"
    )
    assert any("outside the teardown" in p for p in command_problems(bad))


def test_checker_requires_an_exact_compose_file_token() -> None:
    bad = (
        "```bash\ndocker compose -p ytdigest-staging --env-file .env.staging "
        "-f compose.yml.bak ps\n```\n"
    )
    assert any("-f compose.yml" in p for p in command_problems(bad))


def test_every_staging_command_is_explicit() -> None:
    text = DOC.read_text()
    assert len(_commands(text)) >= 8
    assert command_problems(text) == []


def test_teardown_names_the_three_volumes_it_deletes() -> None:
    teardown = _section(DOC.read_text(), H_TEARDOWN)
    for volume in ("pgdata", "audio", "whisper-models"):
        assert f"ytdigest-staging_{volume}" in teardown
    assert "down -v" in teardown


def test_down_v_appears_only_in_the_teardown_section() -> None:
    text = DOC.read_text()
    teardown = _section(text, H_TEARDOWN)
    assert "down -v" not in text.replace(teardown, "")


def test_runbook_states_the_hard_rules() -> None:
    text = " ".join(DOC.read_text().split())
    assert "Owner confirmed (2026-12-16" in text
    assert "Owner confirmation needed" not in text
    assert "production is the native-Ubuntu laptop" in text
    assert "Shared daemon (supported)" in text
    assert "ytdigest-deps:latest" in text and "Shared deps image" in text
    assert "the only thing" not in text
    assert (
        "The owner creates" in text or "Owner actions (agents never run these)" in text
    )
    assert "`IMAGE_TAG`" in text and "shared daemon" in text
    assert "None. The data is disposable" in text
    assert "staging-ytdigest.devopsdojo.click" in text
    # The runbook is linked from the host runbook.
    assert "_docs/staging.md" in (ROOT / "_docs" / "deploy-host.md").read_text()


def test_no_credential_id_or_email_in_the_runbook_or_env_template() -> None:
    for path in (DOC, ENV_EXAMPLE):
        text = path.read_text().replace("git@github.com", "")  # the clone URL
        assert not UUID.search(text), path
        assert not EMAIL.search(text), path
        assert not re.search(r"eyJ[A-Za-z0-9_-]{20,}", text), path


def _env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values


def test_env_template_pins_the_staging_identity() -> None:
    env = _env(ENV_EXAMPLE.read_text())
    assert env["COMPOSE_PROJECT_NAME"] == "ytdigest-staging"
    assert env["WEB_HOST_PORT"] not in ("", "8080", "5173")
    assert env["WHISPER_MODEL"] in ("tiny", "base")
    assert env["SUMMARIZER"] in ("free", "ollama")


def test_env_template_image_tag_is_neither_latest_nor_a_prod_release_name() -> None:
    tag = _env(ENV_EXAMPLE.read_text())["IMAGE_TAG"]
    assert tag.startswith("staging-")
    assert tag != "latest"
    assert not re.fullmatch(r"v\d+\.\d+\.\d+", tag)


def test_env_template_holds_no_secret_or_tunnel_value() -> None:
    env = _env(ENV_EXAMPLE.read_text())
    assert env["POSTGRES_PASSWORD"] == "changeme"
    for key in (
        "ANTHROPIC_API_KEY",
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "CEREBRAS_API_KEY",
        "PUTER_AUTH_TOKEN",
        "ALERT_WEBHOOK_URL",
        "PUBLIC_HOSTNAME",
        "CLOUDFLARED_TUNNEL_ID",
        "CLOUDFLARED_CREDENTIALS_FILE",
    ):
        assert env[key] == "", key
    assert "devopsdojo" not in ENV_EXAMPLE.read_text()


def test_the_real_staging_env_file_is_gitignored() -> None:
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env.staging" in lines
    assert ".env.staging.example" not in lines
