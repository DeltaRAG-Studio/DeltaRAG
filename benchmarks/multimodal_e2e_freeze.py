"""Assemble the fixed author/reviewer slots without promoting rejected annotations."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from multimodal_e2e_corpus import load_manifest
from multimodal_e2e_image_audit import audit

TEAMS = {
    "finance": ("finance_labels", "architecture_labels"),
    "architecture": ("architecture_labels", "screenshot_labels"),
    "screenshots": ("screenshot_labels", "finance_labels"),
}


def sampled(groups: list[dict]) -> list[dict]:
    by_document = defaultdict(list)
    for group in groups:
        by_document[group["document"]].append(group)
    return [
        group
        for rows in by_document.values()
        for group in sorted(
            rows, key=lambda row: sha256(f"20261206:{row['id']}".encode()).hexdigest()
        )[:2]
    ]


def assemble(directory: Path) -> dict:
    manifest = {
        "frozen": False,
        "protocol": "Exp 3 agreed 2026-12-06",
        "review_type": "independent_agents_blind_to_retrieval_results",
        "documents": [],
        "groups": [],
        "source_references": {},
        "review_sample": [],
        "review_blockers": [],
    }
    for category, (author, reviewer) in TEAMS.items():
        stem = f"multimodal-e2e-{category}"
        fixture = (directory / f"{stem}.json").read_bytes()
        fixture_digest = sha256(fixture).hexdigest()
        draft = json.loads(fixture)
        path = directory / f"{stem}-review.json"
        reports = json.loads(path.read_text()) if path.exists() else []
        reviewed_digest = None
        if isinstance(reports, dict):
            reviewed_digest = reports.get("reviewed_fixture_sha256", reports.get("fixture_sha256"))
            reports = reports.get("reviews", [])
        assessments = {report["id"]: report for report in reports}
        manifest["documents"].extend(draft["documents"])
        manifest["source_references"][category] = draft.get(
            "references", draft.get("image_sources", [])
        )
        if category == "screenshots":
            manifest["screenshot_source_notes"] = draft.get("source_notes", {})
            manifest["screenshot_cloud_review"] = draft.get("cloud_review", {})
            for doc in draft["documents"]:
                clearance = manifest["screenshot_cloud_review"].get(doc["id"], {})
                if (
                    clearance.get("indexed_pages") != [doc["first"], doc["last"]]
                    or clearance.get("indexed_pages_cleared") is not True
                    or clearance.get("query_crops_cleared") is not True
                ):
                    manifest["review_blockers"].append(
                        {
                            "id": doc["id"],
                            "reason": "Indexed screenshot pages or query crops lack cloud clearance",
                        }
                    )
        groups = draft["groups"]
        for group in sampled(groups):
            key = group["id"]
            assessment = assessments.get(key, {})
            manifest["review_sample"].append({"id": key, "author": author, "reviewer": reviewer})
            assessment_digest = assessment.get(
                "reviewed_fixture_sha256", assessment.get("fixture_sha256", reviewed_digest)
            )
            if assessment.get("passed") is True and assessment_digest == fixture_digest:
                group.update(review_passed=True, reviewers=[author, reviewer])
            else:
                reason = assessment.get("reason", "No independent review verdict")
                if assessment.get("passed") is True:
                    reason = "Independent review SHA-256 differs from the current fixture"
                manifest["review_blockers"].append(
                    {
                        "id": key,
                        "reason": reason,
                        "concerns": assessment.get("concerns", []),
                    }
                )
        manifest["groups"].extend(groups)
    return manifest


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fixtures", type=Path, default=Path("benchmarks/fixtures"))
    cli.add_argument("--data", type=Path, default=Path("benchmarks/datasets/multimodal-e2e"))
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    manifest = assemble(args.fixtures)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        load_manifest(args.output, args.data, "development")
        manifest["exact_query_image_matches"] = audit(
            manifest["documents"], manifest["groups"], args.data
        )
        manifest["frozen"] = not (
            manifest["review_blockers"] or manifest["exact_query_image_matches"]
        )
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        load_manifest(args.output, args.data, "formal")
    except (FileNotFoundError, ValueError) as error:
        manifest["frozen"] = False
        manifest["preflight_error"] = str(error)
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        print(f"Frozen corpus gate failed: {error}")
        return 1
    print(f"Frozen {len(manifest['documents'])} PDFs and {3 * len(manifest['groups'])} queries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
