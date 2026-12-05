"""Prepare small, labeled Studio samples from upstream datasets."""

from __future__ import annotations

import asyncio
import csv
import json
import re
import sqlite3
from hashlib import sha256
from pathlib import Path

import httpx
from download_benchmarks import BEIR_URLS, DATASETS_DIR, download_beir, download_vidore_tatdqa
from stage0_corpus import public_revisions

HOT_POT_URL = "https://datasets-server.huggingface.co/rows"
HOT_POT_DATASET = "hotpotqa/hotpot_qa"
OUTPUT_DIR = DATASETS_DIR / "studio"


def save(dataset_id: str, documents: list[dict], cases: list[dict]) -> None:
    target = OUTPUT_DIR / f"{dataset_id}.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"documents": documents, "cases": cases}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(target)
    print(f"{dataset_id}: {len(documents)} imports / {len(cases)} examples")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def prepare_beir(name: str) -> None:
    root = DATASETS_DIR / name
    records = {row["_id"]: row for row in read_jsonl(root / "corpus.jsonl")}
    queries = read_jsonl(root / "queries.jsonl")
    relevance: dict[str, dict[str, int]] = {}
    with (root / "qrels" / "test.tsv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            grade = int(row["score"])
            if grade > 0 and row["corpus-id"] in records:
                relevance.setdefault(row["query-id"], {})[row["corpus-id"]] = grade

    # Keep every positive for each selected query. Lexical distractors come from
    # the same official corpus and have no positive label for the current query.
    examples = [row for row in queries if 1 <= len(relevance.get(row["_id"], {})) <= 4][:3]
    selected = dict.fromkeys(doc for query in examples for doc in relevance[query["_id"]])
    positive_ids = set(selected)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE corpus USING fts5(id UNINDEXED, title, body)")
        db.executemany(
            "INSERT INTO corpus VALUES (?, ?, ?)",
            [(key, row["title"], row["text"]) for key, row in records.items()],
        )
        for query in examples:
            terms = re.findall(r"\w+", query["text"].casefold())
            expression = " OR ".join(f'"{term}"' for term in dict.fromkeys(terms))
            if not expression:
                continue
            candidates = db.execute(
                "SELECT id FROM corpus WHERE corpus MATCH ? ORDER BY rank, id LIMIT 40",
                (expression,),
            )
            negatives = [row[0] for row in candidates if row[0] not in positive_ids]
            selected.update(dict.fromkeys(negatives[:4]))

    def title(key: str) -> str:
        return records[key]["title"].strip() or f"{name.upper()} #{key}"

    docs = [
        {"external_id": f"beir/{name}/{key}.md", "title": title(key), "text": records[key]["text"]}
        for key in selected
    ]
    cases = [
        {
            "query": query["text"],
            "expected_sources": [title(key) for key in relevance[query["_id"]]],
            "relevance": {
                f"beir/{name}/{key}.md": grade for key, grade in relevance[query["_id"]].items()
            },
        }
        for query in examples
    ]
    save(f"beir_{name}", docs, cases)


async def prepare_hotpot(client: httpx.AsyncClient) -> None:
    response = await client.get(
        HOT_POT_URL,
        params={
            "dataset": HOT_POT_DATASET,
            "config": "distractor",
            "split": "validation",
            "offset": 0,
            "length": 8,
        },
    )
    response.raise_for_status()
    documents = {}
    cases = []
    for entry in response.json()["rows"]:
        row = entry["row"]
        supporting = list(dict.fromkeys(row["supporting_facts"]["title"]))
        if len(supporting) < 2:
            continue
        context = row["context"]
        aliases = {}
        for title, sentences in zip(context["title"], context["sentences"], strict=True):
            content = "\n\n".join(sentence.strip() for sentence in sentences if sentence.strip())
            fingerprint = sha256(f"{title}\0{content}".encode()).hexdigest()[:16]
            key = f"hotpotqa/{fingerprint}.md"
            aliases[title] = key
            documents[key] = {"external_id": key, "title": title, "text": content}
        cases.append(
            {
                "query": row["question"],
                "answer": row["answer"],
                "expected_sources": supporting,
                "relevance": {aliases[title]: 1 for title in supporting},
                "question_id": row["id"],
            }
        )
        if len(cases) == 3:
            break
    if len(cases) != 3:
        raise ValueError("Could not prepare three HotpotQA multi-source questions")
    save("hotpotqa_distractor", list(documents.values()), cases)


def prepare_vidore() -> None:
    full = DATASETS_DIR / "vidore_tatdqa_full" / "manifest.json"
    small = DATASETS_DIR / "vidore_tatdqa" / "manifest.json"
    manifest_path = full if full.is_file() else small
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    image_root = "vidore_tatdqa_full/images" if manifest_path == full else "vidore_tatdqa/images"
    pages = manifest["pages"] if manifest_path == full else manifest["pages"][:8]
    docs = [
        {
            "external_id": f"vidore/tatdqa/{page['doc_id']}.pdf",
            "title": f"{page['source_pdf']} · p.{page['page']}",
            "asset": f"{image_root}/{page['doc_id']}.jpg",
            "page": int(page["page"]) if str(page["page"]).isdigit() else 1,
            "kind": "visual",
        }
        for page in pages
    ]
    by_id = {doc["external_id"]: doc for doc in docs}
    cases = []
    for row in manifest["queries"]:
        key = f"vidore/tatdqa/{row['relevant_doc_id']}.pdf"
        if key not in by_id:
            continue
        cases.append(
            {
                "query": row["query"],
                "answer": row.get("answer") or "",
                "expected_sources": [by_id[key]["title"]],
                "relevance": {key: 1},
            }
        )
    save("vidore_tatdqa", docs, cases)


def prepare_ultradomain() -> None:
    root = DATASETS_DIR / "ultradomain"
    for domain in ("agriculture", "cs", "legal", "mix"):
        source = root / f"{domain}.jsonl"
        if not source.is_file():
            print(f"ultradomain_{domain}: source missing, skipped")
            continue
        seen: set[str] = set()
        cases: list[dict] = []
        with source.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                context = str(row.get("context") or "")
                if not context or context in seen:
                    continue
                index = len(seen)
                seen.add(context)
                if len(cases) >= 3:
                    continue
                title = next(
                    (part.strip() for part in context.splitlines() if part.strip()),
                    f"Document {index + 1}",
                )
                cases.append(
                    {
                        "query": str(row.get("input") or "").strip(),
                        "expected_sources": [f"{title[:72]} · {index + 1}"],
                        "relevance": {f"ultradomain/{domain}/{index:03d}.md": 1},
                    }
                )
        target = OUTPUT_DIR / f"ultradomain_{domain}.json"
        target.write_text(
            json.dumps(
                {
                    "corpus_jsonl": f"ultradomain/{domain}.jsonl",
                    "docs_count": len(seen),
                    "documents": [],
                    "cases": [case for case in cases if case["query"]],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"ultradomain_{domain}: {len(seen)} documents / {len(cases)} examples")


def prepare_nist() -> None:
    revisions = public_revisions(DATASETS_DIR / "stage0")
    documents = [
        {
            "external_id": "nist/fips203.pdf",
            "title": "NIST FIPS 203 · ML-KEM",
            "asset": f"stage0/{revision.path.name}",
            "kind": "pdf",
            "valid_from": date,
        }
        for revision, date in zip(revisions, ("2023-08-24", "2024-08-13"), strict=True)
    ]
    save(
        "nist_fips203",
        documents,
        [
            {
                "query": "Withdrawal Date August 13, 2024",
                "expected_sources": ["FIPS 203 public draft"],
                "at_time": "2024-01-01T00:00:00Z",
            }
        ],
    )


async def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        await prepare_hotpot(client)
        for name, url in BEIR_URLS.items():
            await download_beir(client, name, url)
            prepare_beir(name)
        full_manifest = DATASETS_DIR / "vidore_tatdqa_full" / "manifest.json"
        if not full_manifest.is_file():
            await download_vidore_tatdqa(client, target_unique_pages=8)
        prepare_vidore()
    prepare_ultradomain()
    prepare_nist()


if __name__ == "__main__":
    asyncio.run(main())
