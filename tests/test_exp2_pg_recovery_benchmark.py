import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INVARIANTS = ("duplicate_lineages", "ghost_hits", "future_hits", "missing_expected_retrieval",
              "stale_generation_writes", "job_recovery_failures", "acknowledged_target_versions_missing")


def run_backend(output: Path, backend: str, *, dsn: str | None = None) -> dict:
    environment = dict(os.environ)
    if dsn is not None:
        environment["DELTARAG_TEST_POSTGRES_DSN"] = dsn
    result = subprocess.run(
        [sys.executable, str(ROOT / "benchmarks/run_exp2_pg_recovery.py"),
         "--backend", backend, "--rounds", "3", "--clients", "4", "--output", str(output)],
        cwd=ROOT, capture_output=True, text=True, timeout=180, check=False, env=environment,
    )
    assert result.returncode == 0, result.stderr
    return json.loads((output / f"{backend}.json").read_text())


def assert_three_checkpoints(evidence: dict, *, paused: bool) -> None:
    assert evidence["background_acked"] > 0
    assert evidence["background_acked_lost"] == 0
    assert 0 < evidence["p50_ready_s"] <= evidence["p95_ready_s"]
    assert [row["kind"] for row in evidence["rounds"]] == ["unclaimed", "claimed", "superseded"]
    assert evidence["sqlite_load_paused_during_recovery"] is paused
    assert [row["late_cas_accepted"] for row in evidence["rounds"] if row["kind"] == "superseded"] == [True]
    for row in evidence["rounds"]:
        assert row["writer_exit"] == -9
        for field in INVARIANTS:
            assert row[field] == 0, row


@pytest.mark.skipif(sys.platform == "win32", reason="Requires POSIX SIGKILL")
def test_sqlite_recovery_benchmark_three_checkpoints(tmp_path):
    assert_three_checkpoints(run_backend(tmp_path, "sqlite"), paused=True)


@pytest.mark.skipif(sys.platform == "win32", reason="Requires POSIX SIGKILL")
def test_postgres_recovery_benchmark_keeps_load_active(tmp_path):
    if os.getenv("DELTARAG_RUN_DOCKER_TESTS") != "1":
        pytest.skip("Enable real PostgreSQL with DELTARAG_RUN_DOCKER_TESTS=1")
    dsn = os.environ.get("DELTARAG_TEST_POSTGRES_DSN")
    assert dsn, "DELTARAG_TEST_POSTGRES_DSN is required for the PostgreSQL recovery arm"
    evidence = run_backend(tmp_path, "postgres", dsn=dsn)
    assert evidence["backend"] == "postgres"
    # The PostgreSQL arm is the one that must survive competing writers, so load stays online.
    assert_three_checkpoints(evidence, paused=False)
