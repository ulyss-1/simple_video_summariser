"""The staging env template rendered by `docker compose config` (#427).

Read-only: `config` renders the model and starts nothing, builds nothing and
touches no volume. Every call passes `-p ytdigest-staging -f compose.yml`
explicitly, never the dev overlay. Marked integration only because it needs the
Docker CLI.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = REPO_ROOT / ".env.staging.example"
HOSTNAME = "staging.example.invalid"
TUNNEL_ID = "00000000-test-test-test-000000000000"
SHELL_VARS = (
    "COMPOSE_FILE",
    "COMPOSE_PROFILES",
    "COMPOSE_PROJECT_NAME",
    "COMPOSE_ENV_FILES",
    "IMAGE_TAG",
    "WEB_HOST_PORT",
    "POSTGRES_PASSWORD",
    "PUBLIC_HOSTNAME",
    "CLOUDFLARED_TUNNEL_ID",
    "CLOUDFLARED_CREDENTIALS_FILE",
)


def _config(tmp_path: Path, *, tunnel: bool) -> dict[str, Any]:
    env_file = tmp_path / ".env.staging"
    text = TEMPLATE.read_text()
    if tunnel:
        creds = tmp_path / "creds.json"
        text = text.replace("PUBLIC_HOSTNAME=\n", f"PUBLIC_HOSTNAME={HOSTNAME}\n")
        text = text.replace(
            "CLOUDFLARED_TUNNEL_ID=\n", f"CLOUDFLARED_TUNNEL_ID={TUNNEL_ID}\n"
        )
        text = text.replace(
            "CLOUDFLARED_CREDENTIALS_FILE=\n", f"CLOUDFLARED_CREDENTIALS_FILE={creds}\n"
        )
    env_file.write_text(text)
    files = ["-f", "compose.yml"] + (["-f", "compose.tunnel.yml"] if tunnel else [])
    env = {k: v for k, v in os.environ.items() if k not in SHELL_VARS}  # noqa: TID251
    result = subprocess.run(
        [
            "docker", "compose", "-p", "ytdigest-staging",
            "--env-file", str(env_file), *files, "config", "--format", "json",
        ],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60, check=False, env=env,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    model: dict[str, Any] = json.loads(result.stdout)
    return model


def test_project_name_is_staging_even_though_compose_yml_says_ytdigest(
    tmp_path: Path,
) -> None:
    assert (REPO_ROOT / "compose.yml").read_text().startswith("name: ytdigest\n")
    assert _config(tmp_path, tunnel=False)["name"] == "ytdigest-staging"


def test_staging_never_renders_a_latest_image_or_a_prod_release_name(
    tmp_path: Path,
) -> None:
    services = _config(tmp_path, tunnel=False)["services"]
    images = {
        n: s["image"]
        for n, s in services.items()
        if str(s.get("image", "")).startswith("ytdigest-")
    }
    assert {"migrate", "web", "transcriber", "api"} <= set(images)
    tag = TEMPLATE.read_text().split("IMAGE_TAG=")[1].splitlines()[0]
    for name, image in images.items():
        if image.startswith(
            ("ytdigest-backend:", "ytdigest-whisper:", "ytdigest-web:")
        ):
            assert image.endswith(f":{tag}"), name
            assert not image.endswith(":latest"), name


def test_web_is_on_the_staging_loopback_port_only(tmp_path: Path) -> None:
    ports = _config(tmp_path, tunnel=False)["services"]["web"]["ports"]
    assert len(ports) == 1
    assert ports[0]["host_ip"] == "127.0.0.1"
    assert ports[0]["published"] == "8081"


def test_staging_uses_the_small_whisper_model_and_no_anthropic_key(
    tmp_path: Path,
) -> None:
    services = _config(tmp_path, tunnel=False)["services"]
    assert services["transcriber"]["environment"]["WHISPER_MODEL"] == "tiny"
    assert services["analyzer"]["environment"]["ANTHROPIC_API_KEY"] == ""
    assert "compose.override.yml" not in json.dumps(services)


def test_tunnel_renders_the_staging_hostname_and_a_non_prod_secret_path(
    tmp_path: Path,
) -> None:
    model = _config(tmp_path, tunnel=True)
    ingress = model["configs"]["cloudflared_config"]["content"]
    assert f"hostname: {HOSTNAME}" in ingress
    secret = model["secrets"]["cloudflared_credentials"]["file"]
    assert secret == str(tmp_path / "creds.json")
    assert "/opt/ytdigest" not in secret


def test_deps_image_stays_latest_and_the_runbook_calls_it_out(tmp_path: Path) -> None:
    # IMAGE_TAG does not apply to the build-only `deps` service: a staging
    # build on a shared daemon retags ytdigest-deps:latest. Documented exception.
    deps = _config(tmp_path, tunnel=False)["services"]["deps"]
    assert deps["image"] == "ytdigest-deps:latest"
    doc = (REPO_ROOT / "_docs" / "staging.md").read_text()
    assert "ytdigest-deps:latest" in doc
    assert "Shared deps image" in doc
