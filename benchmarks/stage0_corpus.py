"""Deterministic PDF revisions and independently specified source markers."""

from dataclasses import dataclass
from pathlib import Path

import pymupdf

TITLE = "Operations Manual"
DOCUMENT = "operations.pdf"
OLD = "ORCHIDLIMIT 30 days"
NEW = "ORCHIDLIMIT 60 days"
MOVED = "COPPERANCHOR"
DELETED = "AMBERRETIRED"
INSERTED = "JUNIPERINSERT"
TABLE = "INDIGOTABLECELL 410"
FUTURE = "MAGENTAFUTURE"
PROTECTED = "COBALTCANARY"


@dataclass(frozen=True)
class Revision:
    name: str
    path: Path
    anchors: tuple[tuple[str, int], ...] = ()
    absent: tuple[str, ...] = ()


def _source_page(
    doc: pymupdf.Document, key: int, version: int, *, rename_sections: bool = False
) -> None:
    page = doc.new_page()
    title = f"{key}. Operations section {key}"
    if rename_sections and key == 4 and version >= 3:
        title = "4. Recovery and continuity"
    offset = 55 if rename_sections else 0
    page.insert_text((50, 72 + offset), title, fontsize=20)
    page.insert_text(
        (50, 115 + offset),
        f"Section {key} contains a distinct maintenance procedure and checkpoint.",
    )
    if key == 2:
        value = OLD if version == 1 else NEW
        page.insert_text((50, 152 + offset), f"{value} for production access and retention.")
    if key == (4 if version >= 3 else 3):
        page.insert_text(
            (50, 152 + offset), f"{MOVED} identifies the immutable recovery checkpoint."
        )
    if key == 6:
        page.insert_text((50, 152 + offset), f"{DELETED} identifies the retired review procedure.")
    if key == 51:
        page.insert_text(
            (50, 152 + offset), f"{INSERTED} records an additional approval checkpoint."
        )
    if key == 52:
        page.insert_text((50, 152 + offset), f"{FUTURE} records the upcoming approval checkpoint.")
    if key in {8, 9}:
        # The second half of the table moves when a page is inserted between its halves.
        for row in range(5):
            y = 210 + row * 20
            page.draw_line((50, y), (330, y))
        for x in (50, 180, 330):
            page.draw_line((x, 210), (x, 290))
        page.insert_text((56, 227 + offset), "Allocation")
        page.insert_text((56, 247 + offset), TABLE if key == 9 else "Primary row 210")
    if key == 10:
        # The figure has the same text caption. Only a vector bar changes.
        for bar in range(6):
            x = 55 + bar * 25
            height = 50 if version == 1 or bar != 2 else 70
            page.draw_rect((x, 290 - height, x + 15, 290), fill=(0.2, 0.4, 0.8))


def controlled_revisions(directory: Path, *, rename_sections: bool = False) -> list[Revision]:
    directory.mkdir()
    specs = [
        ("initial", ((OLD, 2), (MOVED, 3), (DELETED, 6), (TABLE, 9)), (NEW,)),
        ("numeric-and-vector-edit", ((NEW, 2), (MOVED, 3), (TABLE, 9)), (OLD,)),
        ("insert-and-reflow", ((NEW, 3), (MOVED, 5), (INSERTED, 2), (TABLE, 11)), (OLD,)),
        ("delete-page", ((NEW, 3), (MOVED, 5), (TABLE, 10)), (OLD, DELETED)),
        ("scheduled", ((NEW, 3), (FUTURE, 52)), (OLD, DELETED)),
    ]
    revisions = []
    for version, (name, anchors, absent) in enumerate(specs, start=1):
        keys = list(range(1, 51))
        if version >= 3:
            keys.insert(1, 51)
            keys.insert(keys.index(9), 53)
        if version >= 4:
            keys.remove(6)
        if version == 5:
            keys.append(52)
        path = directory / f"v{version}.pdf"
        with pymupdf.open() as doc:
            for key in keys:
                _source_page(doc, key, version, rename_sections=rename_sections)
            doc.save(path, no_new_id=True)
        revisions.append(Revision(name, path, anchors, absent))
    return revisions


PUBLIC_PDFS = (
    (
        "fips203-draft.pdf",
        "NIST.FIPS.203.ipd.pdf",
        "e42caa15e0ce8194f6499608a9b49fa30ce4238fc4cd88852f4b36630df1864e",
    ),
    (
        "fips203-final.pdf",
        "NIST.FIPS.203.pdf",
        "fe1f12f32a7e44ec9fdebbf400cda843a40b506dee676725234dc6f7923b6cac",
    ),
)


def public_revisions(directory: Path) -> list[Revision]:
    from hashlib import sha256
    from urllib.request import Request, urlopen

    directory.mkdir(parents=True, exist_ok=True)
    for name, remote, digest in PUBLIC_PDFS:
        path = directory / name
        if path.exists():
            data = path.read_bytes()
        else:
            request = Request(
                f"https://nvlpubs.nist.gov/nistpubs/FIPS/{remote}",
                headers={"User-Agent": "DeltaRAG-Stage0/1.0"},
            )
            with urlopen(request, timeout=45) as response:
                data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch for {path}")
        if not path.exists():
            path.write_bytes(data)
    return [
        Revision(
            "nist-draft", directory / PUBLIC_PDFS[0][0], (("Withdrawal Date August 13, 2024", 1),)
        ),
        Revision(
            "nist-final", directory / PUBLIC_PDFS[1][0], (), ("Withdrawal Date August 13, 2024",)
        ),
    ]
