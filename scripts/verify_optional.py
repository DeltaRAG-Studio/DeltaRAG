"""Run one opt-in integration group and reject skipped or missing cases."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
# Counts include parameterized cases. Pinning them catches a lost backend or scenario.
GROUPS = {
    "powershell": (2, "Install pwsh and put it on PATH.", [
        "test_deploy_script.py::test_powershell_plan_supports_full_components_proxy_and_ollama",
    ]),
    "codex": (2, "Set DELTARAG_TEST_CODEX_BIN, DELTARAG_RUN_DOCKER_TESTS=1 and DELTARAG_TEST_POSTGRES_DSN.", [
        "test_codex_mcp_image.py::test_real_codex_cli_returns_current_and_historical_image_citations",
    ]),
    "pdf": (4, "Provide the ten Exp 5 files under benchmarks/datasets/{stage0,livingdocbench}.", [
        "test_exp5_benchmark_harness.py::test_ground_truth_opens_all_ten_pdfs_and_rejects_wrong_physical_page",
        "test_exp5_benchmark_harness.py::test_offline_cli_runs_all_arms_and_generates_two_vector_pdfs",
        "test_exp8_hybrid_protocol.py::test_offline_cli_keeps_hybrid_citations_inside_the_shortlist",
        "test_exp8b_hybrid_protocol.py::test_offline_cli_fills_a_page_inside_the_outline",
    ]),
    "qasper": (1, "Provide a frozen PDF under benchmarks/datasets/qasper-weak-holdout.", [
        "test_exp8b_hybrid_protocol.py::test_held_out_qasper_skeleton_uses_no_exp5_question",
    ]),
    "nist": (1, "Provide the SP 800-63 pair under benchmarks/datasets/livingdocbench-intake.", [
        "test_livingdocbench_intake.py::test_real_nist_pair_stays_a_draft_observation",
    ]),
    "sec": (1, "Provide the five filing pairs under benchmarks/datasets/livingdocbench-v2/sec.", [
        "test_livingdocbench_v2.py::test_admitted_sec_pairs_match_local_bytes_when_present",
    ]),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=GROUPS)
    group = parser.parse_args().group
    expected, hint, targets = GROUPS[group]
    if group == "codex" and not (
        os.getenv("DELTARAG_TEST_CODEX_BIN") and os.getenv("DELTARAG_RUN_DOCKER_TESTS") == "1"
        and os.getenv("DELTARAG_TEST_POSTGRES_DSN")
    ):
        print(hint, file=sys.stderr)
        return 2
    with TemporaryDirectory() as tmp:
        report = Path(tmp) / "results.xml"
        result = subprocess.run([
            sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={report}",
            *(f"tests/{target}" for target in targets),
        ], cwd=ROOT, check=False)
        if result.returncode:
            print(hint, file=sys.stderr)
            return result.returncode
        cases = ElementTree.parse(report).findall(".//testcase")
        passed = sum(all(case.find(tag) is None for tag in ("skipped", "failure", "error")) for case in cases)
        if passed != expected or len(cases) != expected:
            print(f"{group}: {passed}/{expected} passed, {len(cases)} collected. {hint}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
