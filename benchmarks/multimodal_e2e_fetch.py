"""Fetch official, pinned PDF sources used for the Exp 3 indexes and query crops."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

from multimodal_e2e_corpus import file_digest


def sources(manifest):
    known = {
        doc.get("pdf", f"{doc['id']}.pdf"): (doc["source"], doc["sha256"])
        for doc in manifest["documents"]
    }
    for references in manifest.get("source_references", {}).values():
        for ref in references:
            known.setdefault(ref["pdf"], (ref["source"], ref["sha256"]))
    for group in manifest["groups"]:
        image = group["image"]
        if image.get("source"):
            known.setdefault(image["pdf"], (image["source"], image["sha256"]))
        if image["pdf"] not in known or image["sha256"] != known[image["pdf"]][1]:
            raise ValueError(f"Missing or inconsistent official query source for {group['id']}")
    return known


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--manifest", type=Path, required=True)
    cli.add_argument("--data", type=Path, default=Path("benchmarks/datasets/multimodal-e2e"))
    args = cli.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(args.manifest.read_text())
    for name, (url, expected) in sources(manifest).items():
        if Path(name).name != name or not url.startswith("https://"):
            raise ValueError(f"Unsafe source entry for {name}")
        target = args.data / name
        if target.exists():
            if file_digest(target) != expected:
                raise ValueError(f"Existing file has the wrong SHA-256: {name}")
            continue
        request = Request(url, headers={"User-Agent": "DeltaRAG Exp3 reproducibility"})
        with (
            urlopen(request, timeout=60) as response,
            NamedTemporaryFile(dir=args.data, suffix=".part", delete_on_close=False) as temporary,
        ):
            copyfileobj(response, temporary)
            temporary.flush()
            if file_digest(Path(temporary.name)) != expected:
                raise ValueError(f"Official download has the wrong SHA-256: {name}")
            Path(temporary.name).replace(target)
        print(f"Verified {name}")


if __name__ == "__main__":
    main()
