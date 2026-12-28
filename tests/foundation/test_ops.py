"""Arquivos de operação: backup restaurável, .env.example completo, compose só em 127.0.0.1."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from xau.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def _bash_usable() -> bool:
    """True se `bash` existe e executa (no Windows, o stub do WSL sem distro não conta)."""
    bash = shutil.which("bash")
    if bash is None:
        return False
    try:
        proc = subprocess.run([bash, "-c", "echo ok"], capture_output=True, timeout=5, check=False)
    except OSError:
        return False
    return proc.returncode == 0 and b"ok" in proc.stdout


@pytest.mark.skipif(not _bash_usable(), reason="bash not available")
def test_backup_script_restorable(db_path: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "bk"
    env = {**os.environ, "BACKUP_DIR": str(out_dir), "PYTHON": sys.executable}
    subprocess.run(["bash", str(ROOT / "scripts" / "backup.sh"), str(db_path)], check=True, env=env)
    (backup,) = list(out_dir.glob("backup-*.db"))
    con = sqlite3.connect(backup)
    tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    con.close()
    assert {"bars", "api_keys", "verdicts"} <= tables


def test_env_example_lists_every_setting() -> None:
    text = (ROOT / ".env.example").read_text("utf-8")
    names = set(re.findall(r"^([A-Z0-9_]+)=", text, flags=re.M))
    assert {n.upper() for n in Settings.model_fields} <= names
    mt5 = (ROOT / ".env.mt5.example").read_text("utf-8")
    client_names = set(re.findall(r"^([A-Z0-9_]+)=", mt5, flags=re.M))
    assert client_names == {
        "MT5_SOURCE", "XAU_API_URL", "XAU_INGEST_KEY", "MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER",
        "ALLOW_REAL_ACCOUNT", "PUSH_INTERVAL_S", "PUSH_QUOTE",
    }
    assert (names & client_names) <= {"XAU_INGEST_KEY"}


def test_compose_binds_localhost_only() -> None:
    compose = (ROOT / "docker-compose.yml").read_text("utf-8")
    assert '"127.0.0.1:8000:8000"' in compose and "./data:/app/data" in compose
    docker = (ROOT / "Dockerfile").read_text("utf-8")
    assert "alembic upgrade head" not in docker
    assert "--factory xau.main:create_app" in docker and "${PORT:-8000}" in docker


def test_render_blueprint_and_sync_workflow_valid() -> None:
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text("utf-8"))
    assert len(blueprint["services"]) == 1
    svc = blueprint["services"][0]
    assert svc["type"] == "web"
    assert svc["runtime"] == "docker"
    assert svc["plan"] == "free"
    assert svc["dockerfilePath"] == "./Dockerfile"
    assert svc["healthCheckPath"] == "/ui"
    env_by_key = {entry["key"]: entry for entry in svc["envVars"]}
    assert "PORT" not in env_by_key
    assert env_by_key["APP_ENV"]["value"] == "prod"
    assert env_by_key["TRUSTED_PROXY_HOPS"]["value"] == "1"
    assert env_by_key["SCHEDULER_ENABLED"]["value"] == "false"
    for secret_key in (
        "DATABASE_URL",
        "UI_SESSION_SECRET",
        "XAU_VERDICTS_KEY",
        "XAU_INGEST_KEY",
        "XAU_ADMIN_KEY",
        "OANDA_API_TOKEN",
        "OANDA_ACCOUNT_ID",
    ):
        entry = env_by_key[secret_key]
        assert entry.get("sync") is False
        assert "value" not in entry

    wf_raw = (ROOT / ".github" / "workflows" / "sync.yml").read_text("utf-8")
    wf = yaml.safe_load(wf_raw)
    assert wf["permissions"] == {}
    triggers = wf.get("on") if "on" in wf else wf.get(True)
    assert isinstance(triggers, dict) and "workflow_dispatch" in triggers
    assert "/v1/internal/sync" in wf_raw
    assert "X-API-Key" in wf_raw
    assert "secrets.XAU_API_URL" in wf_raw
    assert "secrets.XAU_INGEST_KEY" in wf_raw
    assert "onrender.com" not in wf_raw


def test_ci_workflow_valid() -> None:
    raw = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    wf = yaml.safe_load(raw)
    assert wf["permissions"] == {"contents": "read"}
    triggers = wf.get("on", wf.get(True))
    assert triggers["push"] == {"branches": ["main"]}
    assert triggers["pull_request"] == {"branches": ["main"]}
    assert "workflow_dispatch" in triggers
    assert wf["concurrency"] == {
        "group": "xau-engine-ci-${{ github.ref }}",
        "cancel-in-progress": "${{ github.ref != 'refs/heads/main' }}",
    }
    job = wf["jobs"]["check"]
    assert job["runs-on"] == "ubuntu-latest"
    commands = "\n".join(step["run"] for step in job["steps"] if "run" in step)
    assert job["env"]["UV_LOCKED"] == "true"
    assert "uv sync --locked --dev" in commands
    assert "node --check" in commands
    assert "node tests/foundation/dashboard.mjs" in commands
    assert "uv run ruff check ." in commands
    assert "uv run mypy" in commands.splitlines()
    assert "uv run mypy src/xau" in commands
    assert "uv run pytest" in commands
    assert "--cov-fail-under=100" in commands
    assert "onrender.com" not in raw
    assert "secrets." not in raw


def test_calendar_sync_workflow() -> None:
    raw = (ROOT / ".github/workflows/sync-calendar.yml").read_text("utf-8")
    wf = yaml.safe_load(raw)
    assert wf["permissions"] == {}
    triggers = wf.get("on", wf.get(True))
    assert triggers["schedule"] == [{"cron": "0 */6 * * *"}]
    assert "workflow_dispatch" in triggers
    assert wf["concurrency"] == {"group": "xau-engine-calendar-sync", "cancel-in-progress": False}
    (step,) = wf["jobs"]["sync"]["steps"]
    assert step["env"] == {
        "XAU_API_URL": "${{ secrets.XAU_API_URL }}",
        "XAU_INGEST_KEY": "${{ secrets.XAU_INGEST_KEY }}",
    }
    assert '"${XAU_API_URL%/}/v1/ingest/calendar"' in step["run"]
    assert '"X-API-Key: ${XAU_INGEST_KEY}"' in step["run"]
    assert "onrender.com" not in raw


@pytest.mark.parametrize(
    "components,expected",
    [
        ({"price": "synced"}, 0),
        ({"news": "skipped_fresh", "calendar": "unconfigured"}, 0),
        ({"price": "error", "news": "synced"}, 1),
        ({"price": "unknown"}, 1),
        ({"calendar": True}, 1),
        ({}, 1),
    ],
)
def test_sync_response_check(tmp_path: Path, components: dict[str, object], expected: int) -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/sync.yml").read_text("utf-8"))
    script = workflow["jobs"]["sync"]["steps"][-1]["run"]
    check = script.split("<<'PY'\n", 1)[1].split("\nPY", 1)[0]
    response = tmp_path / "response.json"
    response.write_text(json.dumps({"components": components}), encoding="utf-8")
    result = subprocess.run([sys.executable, "-c", check, str(response)], capture_output=True)
    assert result.returncode == expected and b"Traceback" not in result.stderr
