"""Scope market RAG by issuer and publication date or report period, with source excerpts."""
from __future__ import annotations

import calendar
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from unicodedata import normalize

from deltarag.models import MarketDocumentEvidence, SearchHit

DAY = re.compile(r"(?<!\d)(20\d\d)-(\d{1,2})-(\d{1,2})(?!\d)|(?:(20\d\d)\s*年)?\s*(\d{1,2})月\s*(\d{1,2})[日号]")
MONTH = re.compile(r"(?:(20\d\d)\s*年)?\s*(\d{1,2})月\s*(初|上旬|中旬|下旬|末|底)")
PERIODS = (
    ("03-31", "第?一季度|一季报|Q1"),
    ("06-30", "上半年|半年度|半年报|中期报告|中报|Q2"),
    ("09-30", "前三季度|第三季度|三季报|Q3"),
    ("12-31", "全年|年度报告|年报|Q4"),
)
REPORT = re.compile(r"财报|年报|中报|季报|季度报告|累计|营业总?收入|归母|净利润|财务")
PRICE = re.compile(r"股价|收盘价|开盘价|最高价|最低价|成交量|成交额|涨跌幅|行情")
NEWS = re.compile(r"新闻|报道|消息|披露|宣布|公布|合作|中标|回购|产品|审批|项目")
STOP = re.compile(r"公司新闻|有哪些|什么|哪一|哪家|哪种|多少|能否|是否|请问|给出|找到|一下|的|在")
TOKEN = re.compile(r"[\u3400-\u9fff]+|[a-z]+[0-9]+[a-z0-9]*", re.IGNORECASE)


@dataclass(frozen=True)
class DocumentScope:
    kind: str
    issuer: str | None
    start: date
    end: date


@dataclass(frozen=True)
class DocumentCandidate:
    external_id: str
    title: str
    kind: str
    event_date: str
    source_url: str | None
    body: str | None
    body_source_url: str | None
    version: int


def compact(text: str) -> str:
    return re.sub(r"[^\w\u3400-\u9fff]", "", normalize("NFKC", text).lower())


def terms(text: str) -> set[str]:
    out = set()
    for run in TOKEN.findall(text.lower()):
        if run.isascii():
            out.add(run)
        else:
            out.update(run[i:i+2] for i in range(len(run) - 1))
    return out


class MarketDocumentIndex:
    def __init__(self, path: str | Path):
        self.uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(self.connect()) as db:
            self.as_of = date.fromisoformat(db.execute("SELECT as_of FROM snapshot").fetchone()[0])
            self.names = dict(db.execute("SELECT code,name FROM companies"))
        self.codes_by_name = {n: c for c, n in self.names.items()}
        self.name_pattern = re.compile("|".join(map(re.escape, sorted(self.codes_by_name, key=len, reverse=True)))) if self.names else None

    def connect(self):
        conn = sqlite3.connect(self.uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def scope(self, query: str) -> DocumentScope | None:
        q = normalize("NFKC", query)
        codes = {n for n in re.findall(r"(?<!\d)\d{6}(?!\d)", q) if n in self.names}
        if self.name_pattern:
            codes.update(self.codes_by_name[n] for n in self.name_pattern.findall(q))
        if len(codes) > 1:
            return None
        issuer = next(iter(codes), None)
        matches = list(DAY.finditer(q))
        if REPORT.search(q) and not matches and issuer:
            for ending, label in PERIODS:
                m = re.search(rf"(20\d\d)\s*年?\s*(?:{label})", q, re.IGNORECASE)
                if m:
                    day = date.fromisoformat(f"{m[1]}-{ending}")
                    return DocumentScope("report", issuer, day, day) if day <= self.as_of else None
        if PRICE.search(q) and not NEWS.search(q):
            return None
        if len(matches) == 1:
            iso_y, iso_m, iso_d, han_y, han_m, han_d = matches[0].groups()
            try:
                day = date(int(iso_y or han_y or self.as_of.year),
                           int(iso_m or han_m), int(iso_d or han_d))
            except ValueError:
                return None
            return DocumentScope("news", issuer, day, day) if day <= self.as_of else None
        months = list(MONTH.finditer(q))
        if not matches and len(months) == 1 and issuer:
            y, m, phase = months[0].groups()
            y, m = int(y or self.as_of.year), int(m)
            if not 1 <= m <= 12:
                return None
            ranges = {"初": (1, 10), "上旬": (1, 10), "中旬": (11, 20),
                      "下旬": (21, calendar.monthrange(y, m)[1]),
                      "末": (21, calendar.monthrange(y, m)[1]), "底": (21, calendar.monthrange(y, m)[1])}
            low, high = ranges[phase]
            start, end = date(y, m, low), min(date(y, m, high), self.as_of)
            if start <= end:
                return DocumentScope("news", issuer, start, end)
        return None

    def candidates(self, query: str, limit: int = 40) -> list[DocumentCandidate]:
        scope = self.scope(query)
        if scope is None:
            return []
        params = [scope.kind, scope.start.isoformat(), scope.end.isoformat()]
        sql = "SELECT external_id,title,kind,event_date,source_url,body,body_source_url,version FROM documents d"
        sql += " WHERE kind=? AND event_date BETWEEN ? AND ?"
        if scope.issuer:
            sql += " AND EXISTS (SELECT 1 FROM doc_companies c WHERE c.external_id=d.external_id AND c.code=?)"
            params.append(scope.issuer)
        with closing(self.connect()) as db:
            rows = list(db.execute(sql, params))
        cleaned = STOP.sub(" ", MONTH.sub(" ", DAY.sub(" ", query)))
        q = terms(cleaned)
        if scope.issuer:
            n = self.names[scope.issuer]
            q -= terms(n)

        def score(row):
            title = terms(row["title"])
            body = terms((row["body"] or "")[:10000])
            overlap = len(title & q)
            # Optional body coverage cannot outvote multiple matching title terms.
            return overlap, len((body - title) & q)

        ordered = []
        for r in rows:
            title_weight, body_weight = score(r)
            if not scope.issuer and title_weight < 2:
                continue
            ordered.append((-title_weight, -body_weight, r["event_date"], r["external_id"], r))
        return [DocumentCandidate(**dict(x[-1])) for x in sorted(ordered)[:limit]]


def with_market_context(hit: SearchHit, doc: DocumentCandidate, query: str) -> SearchHit:
    """Return a source excerpt without replacing the actual lineage, chunk ID or version."""
    if hit.chunk.version != doc.version or compact(hit.chunk.doc_title or "") != compact(doc.title):
        return hit
    source = doc.body_source_url or doc.source_url
    evidence = MarketDocumentEvidence(
        kind=doc.kind, event_date=date.fromisoformat(doc.event_date), full_body_available=bool(doc.body),
        source_url=source or None,
    )
    if not doc.body:
        return hit.model_copy(update={"market_document": evidence})
    q = terms(query) - terms(doc.title)
    parts = doc.body.split("\n\n")
    ranked = sorted(range(len(parts)), key=lambda i: (-len(terms(parts[i]) & q), i))
    keep = sorted({0, *ranked[:2]})
    excerpt = "\n".join(parts[i] for i in keep)
    excerpt = excerpt if len(excerpt) <= 850 else excerpt[:850] + "…"
    text = f"{doc.title}\n{doc.event_date}｜来源：{source}\n{excerpt}"
    return hit.model_copy(update={"market_document": evidence, "context_envelope": text,
                                  "chunk": hit.chunk.model_copy(update={"text_content": text})})
