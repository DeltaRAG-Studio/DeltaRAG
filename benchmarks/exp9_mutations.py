"""Controlled revisions with three separate gold standards.

The Exp 9 design note originally asked one question of every mutation ("was it invalidated?"),
which conflates three different things a knowledge system can get wrong:

* ``representation`` — did the model input change, so the cached vector is stale by construction?
* ``semantic`` — did the meaning change, including chunks whose own text is untouched but whose
  scope, subject or supporting evidence moved underneath them?
* ``citation`` — did the page or section a passage is cited as belong to?

A hash-based cache is correct if it invalidates exactly the first set. A knowledge system is
*useful* only if it also handles the second, and honest only if it reports the third. Scoring all
three against one gold set would mark correct cache behaviour as failure, which is the mistake
this module exists to avoid.

Each mutation runs on a copy of the parsed chunk list and returns the mutated list plus the three
gold sets, keyed by stable chunk ids. Nothing here touches a PDF on disk.
"""

from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass, field

UNIT_PATTERNS = (
    (re.compile(r"\b(thousand|thousands)\b", re.IGNORECASE), "thousand", "million"),
    (re.compile(r"\b(million|millions)\b", re.IGNORECASE), "million", "billion"),
    (re.compile(r"\b(dollars?|USD)\b", re.IGNORECASE), "dollar", "euro"),
    (re.compile(r"\b(per cent|percent)\b", re.IGNORECASE), "percent", "per mille"),
)

XREF = re.compile(r"\b(?:see|refer to|in accordance with)\s+(?:section|§)\s*([0-9]+(?:\.[0-9]+)*)",
                  re.IGNORECASE)


@dataclass
class Mutation:
    """One controlled revision and the three gold sets it induces."""

    kind: str
    description: str
    chunks: list[dict]
    gold_semantic: set[str] = field(default_factory=set)
    gold_citation: set[str] = field(default_factory=set)
    gold_representation: dict[str, set[str]] = field(default_factory=dict)
    targets: set[str] = field(default_factory=set)
    notes: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "description": self.description,
            "targets": sorted(self.targets),
            "gold_semantic": sorted(self.gold_semantic),
            "gold_citation": sorted(self.gold_citation),
            "gold_representation": {arm: sorted(ids)
                                    for arm, ids in self.gold_representation.items()},
            "notes": self.notes,
        }


def _key(chunk: dict, index: int) -> str:
    return f"{index:06d}:{chunk['exact_hash'][:12]}"


def _index(chunks: list[dict]) -> dict[str, list[int]]:
    grouped: dict[str, list[int]] = {}
    for position, chunk in enumerate(chunks):
        grouped.setdefault(chunk["section_path"], []).append(position)
    return grouped


def _by_section(chunks: list[dict], minimum: int = 3, maximum: int = 25) -> list[str]:
    """Sections sized for a *local* edit: big enough to matter, small enough to isolate."""
    grouped = _index(chunks)
    sized = [(path, len(rows)) for path, rows in grouped.items() if path and len(rows) >= minimum]
    bounded = [item for item in sized if item[1] <= maximum]
    pool = bounded or sized
    return [path for path, _ in sorted(pool, key=lambda item: (-item[1], item[0]))]


def _section_size(chunks: list[dict], path: str) -> int:
    return sum(1 for chunk in chunks if chunk["section_path"] == path)


def _with_keys(chunks: list[dict]) -> list[dict]:
    for position, chunk in enumerate(chunks):
        chunk["key"] = _key(chunk, position)
    return chunks


def _component_values(chunks: list[dict], name: str) -> list[str]:
    """One value per chunk for a component an arm's vector is computed from."""
    if name == "text":
        return [chunk["text"] for chunk in chunks]
    if name == "section_path":
        return [chunk["section_path"] for chunk in chunks]
    if name == "path_text":
        return [f"{chunk['section_path']}\x1f{chunk['text']}" for chunk in chunks]
    if name == "section_text":
        grouped: dict[str, list[str]] = {}
        for chunk in chunks:
            grouped.setdefault(chunk["section_path"], []).append(chunk["text"])
        digests = {path: hashlib.sha1("\x1f".join(rows).encode()).hexdigest()
                   for path, rows in grouped.items()}
        return [f"{chunk['section_path']}\x1f{digests[chunk['section_path']]}"
                for chunk in chunks]
    raise KeyError(name)


def _representation_sets(before: list[dict], after: list[dict], arms: dict[str, tuple]) -> dict:
    """Which chunks change each arm's model input, and which change only their citation.

    `text` is what a content-only arm sees; `path_text` what a concatenating arm sees; and
    `section_text` is the whole section, which is what late chunking pools over.
    """
    changed = {arm: set() for arm in arms}
    for arm, fields in arms.items():
        for name in fields:
            old_values = _component_values(before, name)
            new_values = _component_values(after, name)
            for position, chunk in enumerate(after):
                if old_values[position] != new_values[position]:
                    changed[arm].add(chunk["key"])
    return changed


def heading_rename(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Rename a section title. Body text is untouched, so a content-only key never moves."""
    paths = _by_section(chunks)
    if not paths:
        raise ValueError("no multi-chunk section to rename")
    target_path = paths[0]
    before = [dict(row) for row in chunks]
    mutated = copy.deepcopy(chunks)
    section_name = target_path.split(">")[-1].strip() or target_path
    replacement = f"{section_name} (revised scope)"
    touched = []
    for chunk in mutated:
        if chunk["section_path"] == target_path:
            chunk["section_path"] = target_path.replace(section_name, replacement, 1)
            touched.append(chunk)
    mutated = _with_keys(mutated)
    keys = {chunk["key"] for chunk in touched}
    return Mutation(
        kind="heading_rename",
        description=f"section '{section_name}' renamed to '{replacement}', body text unchanged",
        chunks=mutated,
        gold_semantic=set(keys),
        gold_citation=set(keys),
        gold_representation=_representation_sets(_with_keys(before), mutated, arms),
        targets=keys,
        notes={"section": target_path, "chunks": len(keys),
               "content_hash_stable": True},
    )


def section_move(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Move a section under a different parent: location changes, meaning does not."""
    paths = _by_section(chunks)
    if len(paths) < 2:
        raise ValueError("need two sections to move between")
    source, destination = paths[0], paths[1]
    parent = destination.split(">")[0].strip() or destination
    before = [dict(row) for row in chunks]
    mutated = copy.deepcopy(chunks)
    touched = []
    for chunk in mutated:
        if chunk["section_path"] == source:
            chunk["section_path"] = f"{parent} > {source.split('>')[-1].strip()}"
            touched.append(chunk)
    mutated = _with_keys(mutated)
    keys = {chunk["key"] for chunk in touched}
    return Mutation(
        kind="section_move",
        description=f"section '{source.split('>')[-1].strip()}' moved under '{parent}'",
        chunks=mutated,
        gold_semantic=set(),
        gold_citation=set(keys),
        gold_representation=_representation_sets(_with_keys(before), mutated, arms),
        targets=keys,
        notes={"from": source, "to": parent, "chunks": len(keys)},
    )


def unit_change(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Change a measurement unit inside a table-like chunk: the numbers now mean something else."""
    before = [dict(row) for row in chunks]
    mutated = copy.deepcopy(chunks)
    touched = []
    old_word = new_word = ""
    for pattern, candidate_old, candidate_new in UNIT_PATTERNS:
        hits = [chunk for chunk in mutated
                if chunk["modality"] in {"table", "text"} and pattern.search(chunk["text"])]
        if len(hits) >= 3:
            old_word, new_word = candidate_old, candidate_new
            for chunk in hits:
                chunk["text"] = pattern.sub(new_word, chunk["text"], count=2)
                touched.append(chunk)
            break
    if not touched:
        # Standards and specifications always carry modality, and swapping it changes what is
        # permitted without moving any number.
        modal = re.compile(r"\b(shall|must)\b", re.IGNORECASE)
        hits = [chunk for chunk in mutated
                if chunk["modality"] in {"table", "text"} and modal.search(chunk["text"])]
        if not hits:
            raise ValueError("no unit token and no modal verb to edit")
        old_word, new_word = "shall", "may"
        for chunk in hits[: max(3, len(hits) // 10)]:
            chunk["text"] = modal.sub(new_word, chunk["text"], count=2)
            touched.append(chunk)
    touched = touched[: max(3, len(touched) // 10)]
    mutated = _with_keys(mutated)
    keys = {chunk["key"] for chunk in touched}
    return Mutation(
        kind="unit_change",
        description=f"'{old_word}' rewritten as '{new_word}' in {len(keys)} chunks",
        chunks=mutated,
        gold_semantic=set(keys),
        gold_citation=set(),
        gold_representation=_representation_sets(_with_keys(before), mutated, arms),
        targets=keys,
        notes={"old": old_word, "new": new_word, "chunks": len(keys)},
    )


def term_redefine(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Redefine a term where it is defined; every chunk that leans on it is semantically stale."""
    tokens = {}
    for chunk in chunks:
        for word in re.findall(r"\b[A-Z][A-Za-z-]{5,}\b", chunk["text"]):
            tokens.setdefault(word, []).append(chunk)
    candidates = [(word, rows) for word, rows in tokens.items()
                  if 3 <= len(rows) <= max(4, len(chunks) // 10)]
    if not candidates:
        raise ValueError("no term with a workable support set")
    word, rows = max(candidates, key=lambda item: len(item[1]))
    definition = rows[0]
    before = [dict(row) for row in chunks]
    mutated = copy.deepcopy(chunks)
    for chunk in mutated:
        if chunk["section_path"] == definition["section_path"] and word in chunk["text"]:
            chunk["text"] = chunk["text"].replace(
                word, f"{word} (as redefined in this revision)", 1)
            break
    mutated = _with_keys(mutated)
    representation = _representation_sets(_with_keys(before), mutated, arms)
    dependents = {chunk["key"] for chunk in mutated if word in chunk["text"]}
    return Mutation(
        kind="term_redefine",
        description=f"'{word}' redefined in its definition chunk, {len(dependents)} chunks use it",
        chunks=mutated,
        gold_semantic=dependents,
        gold_citation=set(),
        gold_representation=representation,
        targets=set(representation.get("A", set())) | {chunk["key"] for chunk in mutated
                                                       if "(as redefined" in chunk["text"]},
        notes={"term": word, "dependents": len(dependents),
               "edited_chunks": len(representation.get("A", set()))},
    )


def xref_replace(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Point an existing cross-reference at a different section."""
    carriers = [(chunk, XREF.search(chunk["text"])) for chunk in chunks]
    carriers = [(chunk, match) for chunk, match in carriers if match]
    if not carriers:
        raise ValueError("no cross-reference found")
    chunk, match = carriers[int(rng.integers(0, len(carriers)))]
    old_target = match.group(1)
    digits = old_target.split(".")
    digits[-1] = str(int(digits[-1]) + 1)
    new_target = ".".join(digits)
    before = [dict(row) for row in chunks]
    mutated = copy.deepcopy(chunks)
    edited = None
    for row in mutated:
        if row["exact_hash"] == chunk["exact_hash"] and match.group(0) in row["text"]:
            row["text"] = row["text"].replace(match.group(0), match.group(0).replace(
                old_target, new_target, 1), 1)
            edited = row
            break
    mutated = _with_keys(mutated)
    keys = {edited["key"]} if edited else set()
    return Mutation(
        kind="xref_replace",
        description=f"reference to section {old_target} retargeted to {new_target}",
        chunks=mutated,
        gold_semantic=set(keys),
        gold_citation=set(),
        gold_representation=_representation_sets(_with_keys(before), mutated, arms),
        targets=keys,
        notes={"from": old_target, "to": new_target},
    )


def exception_add(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Insert a narrowing exception under a section; the rules above it are now conditional."""
    paths = _by_section(chunks)
    if not paths:
        raise ValueError("no section to narrow")
    target_path = paths[0]
    mutated = copy.deepcopy(chunks)
    insert_at = max(position for position, chunk in enumerate(mutated)
                    if chunk["section_path"] == target_path)
    added = {
        "order": mutated[insert_at]["order"],
        "section_path": target_path,
        "text": ("Exception: the provisions of this section do not apply to legacy deployments "
                 "approved before the effective date of this revision."),
        "page": mutated[insert_at]["page"],
        "modality": "text",
        "exact_hash": "0" * 64,
        "chars": 0,
    }
    mutated.insert(insert_at + 1, added)
    mutated = _with_keys(mutated)
    existing = {chunk["key"] for chunk in mutated if chunk["section_path"] == target_path}
    return Mutation(
        kind="exception_add",
        description=f"narrowing exception inserted into '{target_path.split('>')[-1].strip()}'",
        chunks=mutated,
        gold_semantic=existing,
        gold_citation=set(),
        # Insertion changes no existing input; only the new chunk needs a vector.
        gold_representation={arm: set() for arm in arms},
        targets=set(),
        notes={"section": target_path, "narrowed_chunks": len(existing)},
    )


def evidence_retract(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Remove a supporting chunk: the claim it backed loses its evidence, not its wording."""
    candidates = [chunk for chunk in chunks if chunk["modality"] == "text" and chunk["chars"] > 200]
    if not candidates:
        raise ValueError("no substantial chunk to retract")
    victim = candidates[int(rng.integers(0, len(candidates)))]
    mutated = [copy.deepcopy(chunk) for chunk in chunks
               if chunk["exact_hash"] != victim["exact_hash"]
               or chunk["section_path"] != victim["section_path"]]
    mutated = _with_keys(mutated)
    support = [chunk for chunk in mutated
               if chunk["section_path"] == victim["section_path"]][:3]
    return Mutation(
        kind="evidence_retract",
        description=(f"chunk on page {victim['page']} retracted; the rest of "
                     f"'{victim['section_path'].split('>')[-1].strip()}' is now unsupported"),
        chunks=mutated,
        gold_semantic={chunk["key"] for chunk in support},
        gold_citation=set(),
        gold_representation={arm: set() for arm in arms},
        targets=set(),
        notes={"retracted_page": victim["page"], "retracted_chars": victim["chars"],
               "orphaned_chunks": len(support)},
    )


def scheduled_effect(chunks: list[dict], arms: dict[str, str], rng) -> Mutation:
    """Mark a section as effective only from a future date: a temporal, not a content, change."""
    paths = _by_section(chunks)
    if not paths:
        raise ValueError("no section to schedule")
    target_path = paths[-1]
    mutated = copy.deepcopy(chunks)
    for chunk in mutated:
        if chunk["section_path"] == target_path:
            chunk["valid_from"] = "2027-01-01T00:00:00+00:00"
    mutated = _with_keys(mutated)
    keys = {chunk["key"] for chunk in mutated if chunk["section_path"] == target_path}
    return Mutation(
        kind="scheduled_effect",
        description=f"section '{target_path.split('>')[-1].strip()}' becomes effective 2027-01-01",
        chunks=mutated,
        gold_semantic=set(),
        gold_citation=set(),
        gold_representation={arm: set() for arm in arms},
        targets=keys,
        notes={"section": target_path, "chunks": len(keys), "valid_from": "2027-01-01"},
    )


MUTATIONS = {
    "heading_rename": heading_rename,
    "section_move": section_move,
    "unit_change": unit_change,
    "term_redefine": term_redefine,
    "xref_replace": xref_replace,
    "exception_add": exception_add,
    "evidence_retract": evidence_retract,
    "scheduled_effect": scheduled_effect,
}

# What a mutation is evidence for, so a reader can tell a cache test from a quality test.
PURPOSE = {
    "heading_rename": "representation blind spot: body text identical, subject changed",
    "section_move": "citation drift without semantic change",
    "unit_change": "measurement semantics change with the text",
    "term_redefine": "dependency staleness with untouched dependents",
    "xref_replace": "reference target changes, evidence set moves",
    "exception_add": "scope narrows without editing the narrowed rules",
    "evidence_retract": "support disappears, wording stays",
    "scheduled_effect": "temporal validity moves, content does not",
}


def apply_all(chunks: list[dict], arms: dict[str, str], seed: int) -> list[Mutation]:
    import numpy as np

    rng = np.random.default_rng(seed)
    results = []
    for name, builder in MUTATIONS.items():
        try:
            results.append(builder(chunks, arms, rng))
        except ValueError as error:
            results.append(Mutation(kind=name, description=f"skipped: {error}", chunks=[],
                                    notes={"skipped": str(error)}))
    return results
