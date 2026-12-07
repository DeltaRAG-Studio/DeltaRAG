from __future__ import annotations

import json
import os
from argparse import Namespace

import pytest

from benchmarks.run_ingest_latency import MILESTONES, STAGES, run, summarize


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_ingest_latency_reports_each_phase_and_mode(tmp_path, backend):
    dsn = None
    if backend == "postgres":
        if os.getenv("DELTARAG_RUN_DOCKER_TESTS") != "1":
            pytest.skip(
                "Enable the live PostgreSQL benchmark smoke with DELTARAG_RUN_DOCKER_TESTS=1"
            )
        dsn = os.environ["DELTARAG_TEST_POSTGRES_DSN"]
    args = Namespace(
        backend=[backend],
        repeats=1,
        mock_delay_ms=5,
        poll_ms=10,
        timeout_s=30,
        output=tmp_path / "ingest-latency.json",
    )

    assert await run(args, dsn) == 0
    report = json.loads(args.output.read_text())
    if dsn:
        assert dsn not in args.output.read_text()
    rows = report["measurements"]
    assert {(item["async_embed"], item["phase"]) for item in rows} == {
        (mode, phase) for mode in [False, True] for phase in ["initial", "numeric-and-vector-edit"]
    }
    assert len(rows) == len(report["summary"]) == 4
    for item in rows:
        assert item["status"] == "ok"
        assert all(item[key] > 0 for key in MILESTONES)
        assert item["vectors_ready_ms"] >= item["searchable_ms"]
        assert item["pages_total"] == 50
        assert item["embedding_items"] >= item["embedding_calls"] > 0
        if item["phase"] == "initial":
            assert item["pages_parsed"] == 50
        else:
            assert 0 < item["pages_parsed"] < 50


def test_ingest_latency_percentiles_exclude_unsuccessful_samples():
    base = {"backend": "sqlite", "async_embed": True, "phase": "initial"}
    rows = [base | {"status": "ok"} | dict.fromkeys(STAGES, value) for value in (10.0, 30.0)]
    rows += [
        base | {"status": state, "response_ms": 9999}
        for state in ("timeout", "failed", "blocked_by_initial")
    ]
    (summary,) = summarize(rows)
    assert summary["samples"] == 5
    assert summary["ok"] == 2
    assert summary["timeout"] == summary["failed"] == summary["blocked"] == 1
    assert summary["response_ms"] == {"p50": 20.0, "p95": 30.0}
