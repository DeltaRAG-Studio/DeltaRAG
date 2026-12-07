#!/usr/bin/env python3
"""Build a local, read-only market document catalog from dated sources and optional bodies."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE snapshot(as_of TEXT PRIMARY KEY);
CREATE TABLE companies(code TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE documents(
    external_id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
    event_date TEXT NOT NULL, source_url TEXT, body TEXT, body_source_url TEXT,
    version INTEGER NOT NULL CHECK(version >= 1)
);
CREATE INDEX documents_by_event ON documents(kind,event_date);
CREATE TABLE doc_companies(
    external_id TEXT REFERENCES documents(external_id), code TEXT REFERENCES companies(code),
    PRIMARY KEY(external_id,code)
) WITHOUT ROWID;
"""


def rows(path):
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def https(url):
    if not isinstance(url, str):
        return None
    parsed = urlsplit(url)
    return url if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password else None


def build(companies_path, sources, out, as_of, bodies=(), export=None):
    out = Path(out)
    if out.exists():
        raise FileExistsError(out)
    companies = {r["code"]: r["name"] for r in rows(companies_path)}
    docs = {}
    for source in sources:
        for record in rows(source):
            kind = record.get("kind")
            if kind not in {"news", "report"}:
                continue
            ext = record["_id"]
            if ext in docs:
                raise ValueError(f"duplicate external id: {ext}")
            event = date.fromisoformat(record["period" if kind == "report" else "published"])
            if event > as_of or not record["title"].strip() or not ext.startswith(kind + ":"):
                raise ValueError(f"invalid market document: {ext}")
            docs[ext] = record, event.isoformat()
    enriched = {}
    for source in bodies:
        for row in rows(source):
            ext = row["_id"]
            if ext not in docs or row["status"] != "body":
                continue
            d, day = docs[ext]
            body = row["body"]
            source_url = https(row["resolved_url"])
            if (d["kind"] == "news" and day == row["published"] and row["source_url"] == d["source_url"]
                    and source_url and hashlib.sha256(body.encode()).hexdigest() == row["body_sha256"]):
                enriched[ext] = (body, source_url, row["body_sha256"])
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=out.parent, suffix=".sqlite", delete=False) as tmp:
        temporary = Path(tmp.name)
    counts = Counter()
    rendered = []
    try:
        with closing(sqlite3.connect(temporary)) as db:
            db.executescript(SCHEMA)
            with db:
                db.execute("INSERT INTO snapshot VALUES(?)", (as_of.isoformat(),))
                db.executemany("INSERT INTO companies VALUES(?,?)", companies.items())
                for ext, (d, event) in docs.items():
                    source = https(d.get("source_url")) or https(d.get("financial_data_url"))
                    body, body_source, digest = enriched.get(ext, (None, None, None))
                    db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)", (
                        ext, d["title"], d["kind"], event, source, body, body_source, d.get("version", 1),
                    ))
                    codes = sorted({c for c in d["companies"] if c in companies})
                    db.executemany("INSERT INTO doc_companies VALUES(?,?)", [(ext, c) for c in codes])
                    counts[d["kind"]] += 1
                    if body:
                        counts["full_body"] += 1
                    if export and d["kind"] == "news":
                        rendered.append({**d, "full_body_available": bool(body), "body": body,
                                         "body_source_url": body_source, "body_sha256": digest,
                                         "representation": "publisher_body" if body else d.get("representation", "publisher_headline"),
                                         "text": d["text"] + ("\n\n" + body if body else "")})
        os.link(temporary, out)
    finally:
        temporary.unlink(missing_ok=True)
    if export:
        with Path(export).open("x", encoding="utf-8") as f:
            for d in rendered:
                f.write(json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n")
    return dict(counts)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--companies", type=Path, required=True)
    p.add_argument("--source", type=Path, nargs="+", required=True)
    p.add_argument("--bodies", type=Path, nargs="*", default=[])
    p.add_argument("--as-of", type=date.fromisoformat, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--export", type=Path)
    args = p.parse_args()
    print(build(args.companies, args.source, args.out, args.as_of, args.bodies, args.export))


if __name__ == "__main__":
    main()
