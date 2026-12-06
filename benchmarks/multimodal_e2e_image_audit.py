"""Look for exact embedded rasters shared by query crops and the indexed PDF pages."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

import pymupdf


def visible_rasters(page):
    for info in page.get_image_info(hashes=True):
        bounds = pymupdf.Rect(info["bbox"]) & page.rect
        if bounds.is_empty or min(info["width"], info["height"]) < 48:
            continue
        yield bounds, info["digest"].hex()


def audit(documents: list[dict], groups: list[dict], data: Path) -> list[dict]:
    with ExitStack() as stack:
        files = {}

        def pdf(name):
            if name not in files:
                files[name] = stack.enter_context(pymupdf.open(data / name))
            return files[name]

        index = defaultdict(set)
        for doc in documents:
            source = pdf(doc.get("pdf", f"{doc['id']}.pdf"))
            for physical in range(doc["first"], doc["last"] + 1):
                for _, digest in visible_rasters(source[physical - 1]):
                    index[digest].add((doc["id"], physical))

        matches = []
        for group in groups:
            image = group["image"]
            page = pdf(image["pdf"])[image["page"] - 1]
            bounds = page.rect
            l, t, r, b = image["bbox"]
            crop = pymupdf.Rect(
                bounds.x0 + l * bounds.width,
                bounds.y0 + t * bounds.height,
                bounds.x0 + r * bounds.width,
                bounds.y0 + b * bounds.height,
            )
            for raster, digest in visible_rasters(page):
                coverage = (raster & crop).get_area() / crop.get_area()
                if coverage >= 0.20 and index.get(digest):
                    matches.append(
                        {
                            "id": group["id"],
                            "source_page": image["page"],
                            "indexed_locations": sorted(index[digest]),
                            "query_crop_fraction": round(coverage, 4),
                            "embedded_raster_digest": digest,
                        }
                    )
        return matches


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--manifest", type=Path, required=True)
    cli.add_argument("--data", type=Path, default=Path("benchmarks/datasets/multimodal-e2e"))
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    manifest = json.loads(args.manifest.read_text())
    matches = audit(manifest["documents"], manifest["groups"], args.data)
    args.output.write_text(json.dumps(matches, indent=2) + "\n")
    print(f"Found {len(matches)} matches ({len({match['id'] for match in matches})} query groups)")


if __name__ == "__main__":
    main()
