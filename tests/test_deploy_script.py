from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import subprocess
from pathlib import Path

import pytest

from deltarag.config import load_config

ROOT = Path(__file__).resolve().parents[1]
CREDENTIAL_KEYS = (
    "POSTGRES_PASSWORD", "RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY", "REDIS_PASSWORD", "DELTARAG_BOOTSTRAP_TOKEN",
)


@pytest.fixture
def docker_stub(tmp_path):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    docker = binaries / "docker"
    docker.write_text(
        """#!/bin/sh
printf '%s|%s|%s|%s\n' "$*" "${DELTARAG_IMAGE:-}" "${DELTARAG_COOKIE_SECURE:-}" "${DELTARAG_INTERNAL_BIND_HOST:-}" >> "$MOCK_DOCKER_LOG"
case "$*" in
  *"ps -a -q app") if [ -n "${MOCK_EXISTING_APP:-}" ]; then printf 'app-container\n'; fi ;;
  "inspect "*) printf 'sha256:old-image\n' ;;
  *"exec "*"paradedb"*) printf 'PGDMP\n' ;;
  *"up "*" app")
    if [ "${MOCK_FAIL_UPGRADE:-}" = yes ] && [ "${DELTARAG_IMAGE:-}" != "sha256:old-image" ]; then
      test -f "$DELTARAG_DATA_DIR/backups/"*/deltarag.db || test -f "$DELTARAG_DATA_DIR/backups/"*/deltarag.dump || exit 9
      exit 1
    fi ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    for tool in ("lsof", "nc"):
        port_probe = binaries / tool
        port_probe.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        port_probe.chmod(0o755)
    log = tmp_path / "docker.log"
    environment = {
        "PATH": str(binaries) + os.pathsep + os.environ["PATH"], "MOCK_DOCKER_LOG": str(log),
    }
    return environment, log


def _run(*args, env=None, check=True, timeout=15):
    return subprocess.run(
        ["sh", "scripts/deploy.sh", *map(str, args)],
        cwd=ROOT, env=env, capture_output=True, text=True, check=check, timeout=timeout,
    )


@pytest.mark.parametrize(("options", "expected"), [
    (("--full", "--components", "postgres"), ["mode=full", "services=app paradedb\n"]),
    (("--full", "--components", "postgres,docling"), [
        "services=app paradedb docling\n", "image=local build", "build_target=runtime",
        "docling_image=ghcr.io/docling-project/docling-serve:v1.41.0",
    ]),
    (("--full", "--components", "postgres,docling", "--version", "v0.2.9"), [
        "image=ghcr.io/deltarag-studio/deltarag:v0.2.9\n", "build_target=runtime",
        "docling_image=ghcr.io/docling-project/docling-serve:v1.41.0",
    ]),
    (("--lite-to-full", "--components", "postgres,docling"), [
        "mode=transition", "services=app paradedb docling\n", "build_target=runtime",
        "docling_image=ghcr.io/docling-project/docling-serve:v1.41.0",
    ]),
    (("--demo",), ["build_target=runtime"]),
    (("--full", "--proxy", "caddy", "--domain", "rag.example.test"), [
        "mode=full", "domain=rag.example.test", "services=app paradedb qdrant rustfs redis caddy",
    ]),
    (("--lite", "--ollama"), ["mode=lite", "services=app ollama"]),
    (("--full", "--components", "postgres", "--ollama"), ["services=app paradedb ollama"]),
    (("--auto-update", "--scheduler", "cron"), ["interval=60m"]),
])
def test_plan_reports_selected_services_and_runs_without_docker(tmp_path, docker_stub, options, expected):
    environment, log = docker_stub
    data = tmp_path / "deployment"
    plan = _run(*options, "--data-dir", data, "--plan", env=environment)
    assert all(line in plan.stdout for line in expected)
    assert not log.exists() and not data.exists()


def test_vllm_preflight_fails_fast_on_unsupported_host(tmp_path):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for tool in ("sh", "dirname", "grep", "uname"):
        (binaries / tool).symlink_to(shutil.which(tool))
    rejected = _run(
        "--full", "--vllm", "--data-dir", tmp_path / "no-gpu",
        env={"PATH": str(binaries)}, check=False, timeout=2,
    )
    assert rejected.returncode != 0
    assert "--ollama" in rejected.stderr


def test_non_loopback_start_keeps_secrets_private_and_reuses_them(tmp_path, docker_stub):
    environment, log = docker_stub
    environment["RUSTFS_ACCESS_KEY"] = "operator-fixture-key"
    data = tmp_path / "public"
    flags = ("--full", "--components", "postgres", "--proxy", "caddy", "--domain", "rag.example.test",
             "--bind", "0.0.0.0", "--data-dir", data, "--no-build")
    _run(*flags, env=environment)
    private = data / ".env.deploy"
    original = private.read_text(encoding="utf-8")
    secrets = dict(line.split("=", 1) for line in original.splitlines() if line)
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert set(secrets) == set(CREDENTIAL_KEYS) - {"RUSTFS_ACCESS_KEY"}
    assert len(set(secrets.values())) == len(secrets)
    assert all(len(value) == 48 and value.isalnum() for value in secrets.values())
    assert "caddy" in log.read_text() and "|true|127.0.0.1" in log.read_text()
    _run(*flags, env=environment)
    assert private.read_text(encoding="utf-8") == original


def _make_database(data):
    data.mkdir()
    with sqlite3.connect(data / "deltarag.db") as connection:
        connection.execute("CREATE TABLE fixture(value TEXT)")
        connection.execute("INSERT INTO fixture VALUES ('retained')")


def test_backup_restore_and_uninstall_preserve_sqlite_data(tmp_path, docker_stub):
    env, log = docker_stub
    data = tmp_path / "lite"
    _make_database(data)
    _run("--data-dir", data, "--backup", env=env)
    (backup,) = (data / "backups").iterdir()
    with sqlite3.connect(data / "deltarag.db") as connection:
        connection.execute("UPDATE fixture SET value = 'changed'")
    _run("--data-dir", data, "--restore", backup, env=env)
    _run("--data-dir", data, "--uninstall", env=env)
    assert "down --remove-orphans" in log.read_text()
    assert "--volumes" not in log.read_text()
    with sqlite3.connect(data / "deltarag.db") as connection:
        assert connection.execute("SELECT value FROM fixture").fetchone() == ("retained",)


def test_failed_upgrade_preserves_recorded_release_and_stops_after_three_attempts(tmp_path, docker_stub):
    env, log = docker_stub
    data = tmp_path / "upgrade"
    _make_database(data)
    (data / ".deployment-image").write_text("ghcr.io/deltarag-studio/deltarag:v0.2.6\n")
    (data / ".deployment-version").write_text("v0.2.6\n")
    release = tmp_path / "release.json"
    release.write_text(json.dumps({"tag_name": "v0.9.9"}))
    env |= {"DELTARAG_RELEASE_API_URL": release.as_uri(), "MOCK_EXISTING_APP": "yes", "MOCK_FAIL_UPGRADE": "yes"}
    for _ in range(3):
        result = _run("--data-dir", data, "--auto-update-once", env=env, check=False)
        assert result.returncode == 1
        assert "Restarting the previous image" in result.stderr
    fourth = _run("--data-dir", data, "--auto-update-once", env=env)
    assert "Skipping v0.9.9" in fourth.stdout
    assert log.read_text().count("pull ghcr.io/deltarag-studio/deltarag:v0.9.9") == 3
    assert log.read_text().count("app|sha256:old-image|") == 3
    assert len(list((data / "backups").glob("*/deltarag.db"))) == 3
    assert (data / ".deployment-version").read_text().strip() == "v0.2.6"


@pytest.mark.parametrize(("current", "latest", "decision"), [
    ("v0.3.0-rc.1", "v0.2.9", "hold"),
    ("v0.3.0", "v0.3.0-rc.1", "hold"),
    ("v0.3.0-rc.1", "v0.3.0-rc.2", "hold"),
    ("v0.2.9", "v0.2.9", "current"),
    ("v0.3.0-rc.1", "v0.3.0", "upgrade"),
    ("v0.2.9", "v0.2.10", "upgrade"),
    ("v0.9.9", "v0.10.0", "upgrade"),
    ("v0.2.9", "v0.3.0-rc.1", "upgrade"),
])
def test_auto_update_holds_when_latest_release_is_not_newer(tmp_path, docker_stub, current, latest, decision):
    env, log = docker_stub
    data = tmp_path / "deploy"
    data.mkdir()
    (data / ".deployment-version").write_text(f"{current}\n", encoding="utf-8")
    release = tmp_path / "release.json"
    release.write_text(json.dumps({"tag_name": latest}), encoding="utf-8")
    env["DELTARAG_RELEASE_API_URL"] = release.as_uri()
    result = _run("--data-dir", data, "--auto-update-once", env=env)
    assert (data / ".deployment-version").read_text(encoding="utf-8").strip() == (
        latest if decision == "upgrade" else current
    )
    if decision == "upgrade":
        assert f"New release detected: {current} -> {latest}" in result.stdout
        assert f"pull ghcr.io/deltarag-studio/deltarag:{latest}" in log.read_text(encoding="utf-8")
        return
    assert not log.exists()
    if decision == "current":
        assert f"Up to date ({latest})" in result.stdout
        return
    assert f"Holding at {current}; latest release {latest} is not newer." in result.stdout


def test_v029_docling_upgrade_rolls_back_after_backup(tmp_path, docker_stub):
    env, log = docker_stub
    data = tmp_path / "from-v029"
    _make_database(data)
    (data / ".deployment-components").write_text("postgres,docling\n")
    (data / ".deployment-image").write_text("ghcr.io/deltarag-studio/deltarag:v0.2.9-docling\n")
    (data / ".deployment-version").write_text("v0.2.9\n")
    release = tmp_path / "release.json"
    release.write_text(json.dumps({"tag_name": "v0.3.0"}))
    env |= {
        "DELTARAG_RELEASE_API_URL": release.as_uri(),
        "MOCK_EXISTING_APP": "yes",
        "MOCK_FAIL_UPGRADE": "yes",
    }
    result = _run("--full", "--data-dir", data, "--auto-update-once", env=env, check=False)
    assert result.returncode == 1
    assert "Restarting the previous image (sha256:old-image)" in result.stderr
    text = log.read_text()
    assert "pull ghcr.io/deltarag-studio/deltarag:v0.3.0" in text
    assert "pull ghcr.io/docling-project/docling-serve:v1.41.0" in text
    assert "v0.3.0-docling" not in text
    assert list((data / "backups").glob("*/deltarag.dump"))
    assert (data / ".deployment-version").read_text().strip() == "v0.2.9"


def test_demo_full_upgrade_backs_up_postgres_not_sqlite(tmp_path, docker_stub):
    """demo-full must back up PostgreSQL; the SQLite branch aborts the upgrade.

    Regression: uses_postgres() originally only matched MODE=full, so an
    auto-upgrade of a demo-full deployment tried to back up a nonexistent
    data/demo-full/deltarag.db and failed before pulling the new image.
    """
    env, log = docker_stub
    data = tmp_path / "demo-full"
    data.mkdir()
    (data / ".deployment-image").write_text("ghcr.io/deltarag-studio/deltarag:v0.3.3\n")
    (data / ".deployment-version").write_text("v0.3.3\n")
    release = tmp_path / "release.json"
    release.write_text(json.dumps({"tag_name": "v0.3.4"}))
    env |= {
        "DELTARAG_RELEASE_API_URL": release.as_uri(),
        "MOCK_EXISTING_APP": "yes",
    }
    result = _run("--demo-full", "--data-dir", data, "--auto-update-once", env=env)
    assert result.returncode == 0
    # A pg_dump was taken, not a SQLite snapshot.
    assert list((data / "backups").glob("*/deltarag.dump"))
    assert not list((data / "backups").glob("*/deltarag.db"))
    assert "pull ghcr.io/deltarag-studio/deltarag:v0.3.4" in log.read_text()
    assert (data / ".deployment-version").read_text().strip() == "v0.3.4"


def test_docling_auto_update_preserves_selected_variant(tmp_path, docker_stub):
    env, log = docker_stub
    data = tmp_path / "full"
    data.mkdir()
    (data / ".deployment-components").write_text("postgres,docling\n")
    (data / ".deployment-image").write_text("ghcr.io/deltarag-studio/deltarag:v0.2.9-docling\n")
    release = tmp_path / "release.json"
    release.write_text(json.dumps({"tag_name": "v0.2.9"}))
    env["DELTARAG_RELEASE_API_URL"] = release.as_uri()
    unchanged = _run("--full", "--data-dir", data, "--auto-update-once", env=env)
    assert "Up to date (v0.2.9)" in unchanged.stdout
    release.write_text(json.dumps({"tag_name": "v0.3.0"}))
    _run("--full", "--data-dir", data, "--auto-update-once", env=env)
    text = log.read_text()
    assert "pull ghcr.io/deltarag-studio/deltarag:v0.3.0" in text
    assert "v0.3.0-docling" not in text
    assert "pull ghcr.io/docling-project/docling-serve:v1.41.0" in text
    assert (data / ".deployment-version").read_text().strip() == "v0.3.0"


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell is unavailable")
@pytest.mark.parametrize(("components", "docling_image"), [
    ("postgres", ""),
    ("postgres,docling", "ghcr.io/docling-project/docling-serve:v1.41.0"),
])
def test_powershell_plan_supports_full_components_proxy_and_ollama(tmp_path, components, docling_image):
    data = tmp_path / "windows"
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-File", "scripts/deploy.ps1", "-Full", "-Components", components,
         "-Proxy", "caddy", "-Domain", "rag.example.test", "-Ollama", "-DataDir", str(data), "-Plan"],
        cwd=ROOT, check=True, capture_output=True, text=True, timeout=30,
    )
    services = "app paradedb docling ollama caddy" if docling_image else "app paradedb ollama caddy"
    assert f"services={services}" in result.stdout
    assert "build_target=runtime" in result.stdout
    assert f"docling_image={docling_image}" in result.stdout
    assert "-docling" not in result.stdout
    assert not data.exists()


@pytest.mark.parametrize(("options", "port"), [((), 18080), (("--port", "24468"), 24468)])
def test_occupied_port_stops_fresh_start(tmp_path, docker_stub, options, port):
    env, log = docker_stub
    nc = tmp_path / "bin" / "nc"
    nc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    result = _run(*options, "--data-dir", tmp_path / "conflict", env=env, check=False)
    assert result.returncode == 1
    assert f"{port} is already in use" in result.stderr
    assert " up -d " not in log.read_text(encoding="utf-8")


def test_default_deploy_url_uses_published_port(tmp_path, docker_stub):
    env, _ = docker_stub
    result = _run("--data-dir", tmp_path / "lite", "--no-build", env=env)
    assert "http://localhost:18080" in result.stdout


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=sync-test@example.com", "-c", "user.name=Sync Test", *args],
        check=True, capture_output=True, text=True,
    )


def _sync_repos(tmp_path: Path) -> tuple[Path, Path]:
    origin = tmp_path / "origin"
    clone = tmp_path / "clone"
    subprocess.run(["git", "init", "-b", "main", str(origin)], check=True, capture_output=True, text=True)
    (origin / "README").write_text("v1\n", encoding="utf-8")
    _git(origin, "add", "README")
    _git(origin, "commit", "-m", "v1")
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True, text=True)
    return origin, clone


def test_auto_sync_fast_forwards_and_skips_a_dirty_tree(tmp_path):
    origin, clone = _sync_repos(tmp_path)
    (origin / "README").write_text("v2\n", encoding="utf-8")
    _git(origin, "add", "README")
    _git(origin, "commit", "-m", "v2")
    env = {**os.environ, "DELTARAG_SYNC_ROOT": str(clone)}
    data = tmp_path / "data"
    result = _run("--auto-sync-once", "--data-dir", data, env=env)
    assert "Fast-forwarded main to origin/main." in result.stdout
    assert (clone / "README").read_text(encoding="utf-8") == "v2\n"

    (clone / "README").write_text("local edit\n", encoding="utf-8")
    (origin / "README").write_text("v3\n", encoding="utf-8")
    _git(origin, "add", "README")
    _git(origin, "commit", "-m", "v3")
    skipped = _run("--auto-sync-once", "--data-dir", data, env=env)
    assert "uncommitted changes" in skipped.stdout
    assert (clone / "README").read_text(encoding="utf-8") == "local edit\n"


def test_auto_sync_merges_divergence_and_aborts_conflicts(tmp_path):
    origin, clone = _sync_repos(tmp_path)
    (clone / "NOTES").write_text("local\n", encoding="utf-8")
    _git(clone, "add", "NOTES")
    _git(clone, "commit", "-m", "local note")
    (origin / "EXTRA").write_text("remote\n", encoding="utf-8")
    _git(origin, "add", "EXTRA")
    _git(origin, "commit", "-m", "remote extra")
    env = {**os.environ, "DELTARAG_SYNC_ROOT": str(clone)}
    data = tmp_path / "data"
    merged = _run("--auto-sync-once", "--data-dir", data, env=env)
    assert "Merged origin/main into main." in merged.stdout
    assert (clone / "EXTRA").read_text(encoding="utf-8") == "remote\n"
    assert (clone / "NOTES").read_text(encoding="utf-8") == "local\n"

    (clone / "README").write_text("local readme\n", encoding="utf-8")
    _git(clone, "add", "README")
    _git(clone, "commit", "-m", "local readme")
    (origin / "README").write_text("remote readme\n", encoding="utf-8")
    _git(origin, "add", "README")
    _git(origin, "commit", "-m", "remote readme")
    before = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout
    conflicted = _run("--auto-sync-once", "--data-dir", data, env=env)
    after = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout
    assert "conflicted" in conflicted.stdout
    assert after == before
    assert (clone / "README").read_text(encoding="utf-8") == "local readme\n"
    assert subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "-q", "--verify", "MERGE_HEAD"],
        check=False, capture_output=True,
    ).returncode != 0


def test_demo_reset_sandbox_directory_wins_over_demo_data_dir(tmp_path):
    env = os.environ.copy()
    env.pop("DELTARAG_DEMO_SNAPSHOT_DIR", None)
    env["DELTARAG_DEMO_DATA_DIR"] = str(tmp_path / "demo")
    env["DELTARAG_DEMO_SANDBOX_DIR"] = str(tmp_path / "sandbox")
    env["DELTARAG_DEMO_COMPOSE"] = str(tmp_path / "demo-full.yml")
    result = subprocess.run(
        ["bash", "scripts/demo_reset.sh", "--paths"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )
    assert f"data={tmp_path / 'sandbox'}\n" in result.stdout
    assert f"snapshot={tmp_path / 'sandbox'}-snapshot\n" in result.stdout
    assert f"compose={tmp_path / 'demo-full.yml'}\n" in result.stdout

    env.pop("DELTARAG_DEMO_SANDBOX_DIR")
    plain = subprocess.run(
        ["bash", "scripts/demo_reset.sh", "--paths"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )
    assert f"data={tmp_path / 'demo'}\n" in plain.stdout
    assert f"snapshot={ROOT / 'data' / 'demo-snapshot'}\n" in plain.stdout


def test_auto_sync_plan_and_held_back_status(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / ".deployment-version").write_text("v0.3.3\n", encoding="utf-8")
    (data / ".autoupdate-failed").write_text("v0.3.4 3\nv0.3.2 1\n", encoding="utf-8")
    status = _run("--auto-update-status", "--data-dir", data)
    assert "Current version: v0.3.3" in status.stdout
    assert "Held back:" in status.stdout
    assert "v0.3.4" in status.stdout
    assert "v0.3.2" not in status.stdout.split("Held back:", 1)[1].splitlines()[0]

    plan = _run("--auto-sync", "--plan", "--data-dir", data)
    assert "action=auto-sync\n" in plan.stdout
    assert "--auto-sync-once" in plan.stdout
    assert "--auto-update-once" not in plan.stdout

    both = _run("--auto-update", "--auto-sync", "--plan", "--data-dir", data)
    command = both.stdout.split("command=", 1)[1]
    assert "action=auto-update\n" in both.stdout
    assert "--auto-sync-once" in command
    assert "--auto-update-once" in command


def test_compose_redis_password_is_encoded_in_runtime_configuration(monkeypatch):
    monkeypatch.setenv("DELTARAG_REDIS_URL", "redis://redis:6379/0")
    monkeypatch.setenv("DELTARAG_REDIS_PASSWORD", "test:fixture@pass")
    assert load_config().storage.redis_url == "redis://:test%3Afixture%40pass@redis:6379/0"
