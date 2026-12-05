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
    manifest = json.loads((DATASETS_DIR / "vidore_tatdqa" / "manifest.json").read_text())
    docs = [
        {
            "external_id": f"vidore/tatdqa/{page['doc_id']}.pdf",
            "title": f"{page['source_pdf']} · p.{page['page']}",
            "asset": f"vidore_tatdqa/images/{page['doc_id']}.jpg",
            "page": int(page["page"]),
            "kind": "visual",
        }
        for page in manifest["pages"][:8]
    ]
    by_id = {doc["external_id"]: doc for doc in docs}
    cases = []
    for row in manifest["queries"]:
        key = f"vidore/tatdqa/{row['relevant_doc_id']}.pdf"
        if key in by_id:
            cases.append(
                {
                    "query": row["query"],
                    "answer": row["answer"],
                    "expected_sources": [by_id[key]["title"]],
                    "relevance": {key: 1},
                }
            )
    save("vidore_tatdqa", docs, cases)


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
        await download_vidore_tatdqa(client, target_unique_pages=8)
        prepare_vidore()
    prepare_nist()


if __name__ == "__main__":
    asyncio.run(main())
