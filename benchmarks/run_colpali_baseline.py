"""Prepare a ColPali / ColQwen2 page-retrieval run. Default is a dry run.

The dry run counts local pages and refuses to download weights. An actual run
requires torch with MPS or CUDA in an environment outside the project .venv.
This machine check does not invent Recall or storage numbers.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import platform
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASETS = ROOT / "benchmarks/datasets"
TATDQA = DATASETS / "vidore_tatdqa" / "manifest.json"
EXP3_SUMMARY = ROOT / "benchmarks/evidence/multimodal-e2e-2026-12-06/formal-docling/summary.json"


def _torch_status() -> dict[str, object]:
    if importlib.util.find_spec("torch") is None:
        return {"installed": False, "mps": False, "cuda": False}
    import torch

    return {
        "installed": True,
        "version": torch.__version__,
        "mps": bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()),
        "cuda": bool(torch.cuda.is_available()),
    }


def _tatdqa() -> dict[str, object]:
    if not TATDQA.is_file():
        return {"present": False, "path": str(TATDQA)}
    manifest = json.loads(TATDQA.read_text())
    pages = len(manifest.get("pages", []))
    return {
        "present": True,
        "pages": pages,
        "queries": len(manifest.get("queries", [])),
        "pages_in_multimodal_report": 277,
        "is_the_reported_full_set": pages == 277,
    }


def _exp3() -> dict[str, object]:
    if not EXP3_SUMMARY.is_file():
        return {"present": False, "path": str(EXP3_SUMMARY)}
    summary = json.loads(EXP3_SUMMARY.read_text())
    documents = summary.get("documents") or summary.get("docs") or []
    return {
        "present": True,
        "summary_keys": sorted(summary)[:12],
        "document_count": len(documents) if isinstance(documents, list) else None,
    }


def plan(model: str) -> dict[str, object]:
    device = _torch_status()
    runnable = bool(device["installed"] and (device["mps"] or device["cuda"]))
    return {
        "protocol": "colpali-page-baseline-dry",
        "model": model,
        "metrics_when_executed": ["page_recall_at_4", "ndcg_at_5", "kb_per_page", "update_latency_s"],
        "bbox": "multi-vector MaxSim does not by itself emit a text-grounded bounding box",
        "exp3": _exp3(),
        "tatdqa": _tatdqa(),
        "torch": device,
        "python": platform.python_version(),
        "machine": platform.machine(),
        "can_execute_here": runnable,
        "executed": False,
        "account_invoice_verified": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="vidore/colqwen2-v1.0")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    payload = plan(args.model)
    if args.execute and not payload["can_execute_here"]:
        payload["blocker"] = "torch with MPS or CUDA is not available in this interpreter"
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    if args.execute:
        payload["blocker"] = "weight download and scoring are not started by this dry-run script"
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
