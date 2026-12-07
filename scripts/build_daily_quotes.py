#!/usr/bin/env python3
"""Build or append a DeltaRAG read-only daily-quote snapshot from JSONL."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

SCHEMA = """
CREATE TABLE snapshot(as_of TEXT PRIMARY KEY);
CREATE TABLE securities(code TEXT PRIMARY KEY, name TEXT NOT NULL, exchange TEXT NOT NULL);
CREATE TABLE quotes(
    code TEXT NOT NULL REFERENCES securities(code), trade_date TEXT NOT NULL,
    open TEXT NOT NULL, close TEXT NOT NULL, high TEXT NOT NULL, low TEXT NOT NULL,
    volume_lots TEXT, volume_shares TEXT, amount_cny TEXT, change_pct TEXT,
    source TEXT NOT NULL, source_url TEXT NOT NULL, document_id TEXT NOT NULL,
    PRIMARY KEY(code, trade_date)
) WITHOUT ROWID;
"""
VALUE_KEYS = ("open", "close", "high", "low", "volume_lots", "volume_shares", "amount_cny", "change_pct")


def read(path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def document_id(code, day, bucket):
    label = ((day - timedelta(days=day.weekday())).isoformat() if bucket == "week"
             else f"{day.year}Q{(day.month + 2) // 3}")
    return f"price:{code}:{label}"


def build(companies_path, inputs, dest, as_of, bucket="week", seed=None):
    """Reject duplicates and malformed records, publish the SQLite file atomically."""
    companies = {}
    for r in read(companies_path):
        code, name, exchange = r["code"], r["name"], r["exchange"]
        if (not re.fullmatch(r"[0-9]{6}", code) or code in companies or not name.strip()
                or exchange not in {"sh", "sz", "bj"}):
            raise ValueError(f"invalid security: {code}")
        companies[code] = (name, exchange)
    if not companies:
        raise ValueError("security list is empty")
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(dest)
    with NamedTemporaryFile(dir=dest.parent, suffix=".sqlite", delete=False) as f:
        temporary = Path(f.name)
    try:
        with closing(sqlite3.connect(temporary)) as db:
            if seed:
                with closing(sqlite3.connect(Path(seed).resolve().as_uri() + "?mode=ro", uri=True)) as old:
                    old.backup(db)
                prior_day = date.fromisoformat(db.execute("SELECT as_of FROM snapshot").fetchone()[0])
                prior_names = {c: (n, e) for c, n, e in db.execute("SELECT code, name, exchange FROM securities")}
                if as_of < prior_day or prior_names != companies:
                    raise ValueError("append requires same securities and a non-decreasing snapshot date")
            else:
                db.executescript(SCHEMA)
                db.executemany("INSERT INTO securities VALUES(?,?,?)",
                               [(code, *data) for code, data in companies.items()])
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("DELETE FROM snapshot")
                db.execute("INSERT INTO snapshot VALUES (?)", (as_of.isoformat(),))
                inserted = 0
                for path in inputs:
                    for r in read(path):
                        code = r["code"]
                        trade_date = date.fromisoformat(r["date"])
                        source_url = urlsplit(r["source_url"])
                        if (code not in companies or r.get("exchange") != companies[code][1]
                                or trade_date > as_of or r.get("adjustment") != "none"
                                or source_url.scheme != "https" or not source_url.hostname
                                or source_url.username or source_url.password or not r["source"].strip()):
                            raise ValueError(f"invalid quote metadata: {code} / {trade_date}")
                        o, c, h, low = (Decimal(str(r[k])) for k in VALUE_KEYS[:4])
                        if not all(v.is_finite() for v in (o, c, h, low)) or not 0 < low <= min(o, c) <= max(o, c) <= h:
                            raise ValueError(f"invalid OHLC: {code} / {trade_date}")
                        db.execute("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                            code, trade_date.isoformat(), *(str(r[k]) if r.get(k) is not None else None
                                                          for k in VALUE_KEYS),
                            r["source"], r["source_url"], document_id(code, trade_date, bucket),
                        ))
                        inserted += 1
                if not inserted:
                    raise ValueError("no quotes supplied")
            count = db.execute("SELECT count(*) FROM quotes").fetchone()[0]
        # A direct link refuses to overwrite a concurrently created snapshot.
        os.link(temporary, dest)
        return inserted, count
    finally:
        temporary.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--companies", required=True, type=Path)
    p.add_argument("--quotes", required=True, nargs="+", type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--as-of", required=True, type=date.fromisoformat)
    p.add_argument("--seed", type=Path)
    p.add_argument("--bucket", choices=("week", "quarter"), default="week")
    args = p.parse_args()
    new, total = build(args.companies, args.quotes, args.out, args.as_of, args.bucket, args.seed)
    print(f"inserted={new} total={total}")


if __name__ == "__main__":
    main()
