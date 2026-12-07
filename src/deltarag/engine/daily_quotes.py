"""Opt-in, exact daily A-share evidence backed by a read-only quote snapshot."""
from __future__ import annotations

import asyncio
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING
from unicodedata import normalize

from deltarag.models import CollectionInfo, DailyQuoteEvidence, SearchDegradation, SearchHit

if TYPE_CHECKING:
    from deltarag.storage.base import StorageBackend

_DAY = re.compile(
    r"(?<![0-9])(20\d{2})-(\d{1,2})-(\d{1,2})(?![0-9])"
    r"|(?:(20\d{2})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]"
)
_SPLIT = re.compile(r"[？?。；;，,、\s]*(?:另请(?:同时)?|另外|以及|并(?:请|给出|列出|查)|同时)[\s，,]*")
_NON_QUOTE = re.compile(r"新闻|财报|年报|中报|季报|季度|营收|营业总?收入|净利润|报道|公告|回购|收购")
_FIELDS = (
    ("close", r"收盘|收市|收在"),
    ("open", r"开盘|开市|开在"),
    ("high", r"最高(?:摸到|到了|价|成交|交易|点)|高点"),
    ("low", r"最低(?:价|成交|交易|点)|低点"),
    ("volume_lots", r"成交(?:量[^。？?；;]{0,8}|了?\s*)多少手"),
    ("volume_shares", r"成交(?:量[^。？?；;]{0,8}|了?\s*)多少股"),
    ("amount_cny", r"成交额|成交金额"),
    ("change_pct", r"涨跌幅|涨了多少[％%]|跌了多少[％%]"),
)
_COLUMNS = (
    "open", "close", "high", "low", "volume_lots", "volume_shares", "amount_cny", "change_pct"
)


@dataclass(frozen=True)
class QuoteIntent:
    code: str
    day: date
    field: str
    rag_query: str = ""

@dataclass(frozen=True)
class QuoteResolution:
    intent: QuoteIntent
    hit: SearchHit | None
    note: SearchDegradation | None


class DailyQuoteIndex:
    """Snapshot metadata is loaded once. The lookup uses the SQL primary key per request."""

    def __init__(self, path: str | Path):
        self.uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(self.connect()) as db:
            self.as_of = date.fromisoformat(db.execute("SELECT as_of FROM snapshot").fetchone()[0])
            securities = db.execute("SELECT code, name FROM securities ORDER BY code").fetchall()
        self.securities = {row["code"]: row["name"] for row in securities}

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def codes(self, query: str) -> set[str]:
        codes = {m for m in re.findall(r"(?<![0-9])[0-9]{6}(?![0-9])", query) if m in self.securities}
        # Prefer a longer literal name to an overlapping substring.
        remaining = query
        for code, name in sorted(self.securities.items(), key=lambda item: -len(item[1])):
            if name and name in remaining:
                codes.add(code)
                remaining = remaining.replace(name, "\0")
        return codes

    def _part(self, quote: str, other: str = "") -> QuoteIntent | None:
        if _NON_QUOTE.search(quote):
            return None
        matches = list(_DAY.finditer(quote))
        fields = [name for name, rgx in _FIELDS if re.search(rgx, quote)]
        if len(matches) != 1 or not (fields or re.search(r"行情|日线|股价|开高低收", quote)):
            return None
        codes = self.codes(quote) or self.codes(other)
        if len(codes) != 1:
            return None
        iso_y, iso_m, iso_d, han_y, han_m, han_d = matches[0].groups()
        try:
            day = date(int(iso_y or han_y or self.as_of.year), int(iso_m or han_m),
                       int(iso_d or han_d))
        except ValueError:
            return None
        return QuoteIntent(next(iter(codes)), day, fields[0] if len(fields) == 1 else "all", other)

    def intent(self, query: str) -> QuoteIntent | None:
        # Split only explicit connectors, and never infer dates from other clauses.
        text = normalize("NFKC", query).strip()
        for join in reversed(list(_SPLIT.finditer(text))):
            other = text[:join.start()].rstrip(" ?。；;，,")
            if other and not self._part(other):
                part = self._part(text[join.end():], other)
                if part:
                    return part
            other = text[join.end():].strip()
            if other and not self._part(other):
                part = self._part(text[:join.start()], other)
                if part:
                    return part
        return self._part(text)

    def get(self, match: QuoteIntent) -> DailyQuoteEvidence | None:
        if match.day > self.as_of:
            return None
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT q.*, s.name, s.exchange FROM quotes AS q JOIN securities AS s USING(code)"
                " WHERE q.code = ? AND q.trade_date = ?",
                (match.code, match.day.isoformat()),
            ).fetchone()
        if row is None or (match.field != "all" and row[match.field] is None):
            return None
        return DailyQuoteEvidence(
            **dict(row), requested_field=match.field,
            requested_value=None if match.field == "all" else row[match.field],
        )


def matches_quote_text(text: str, quote: DailyQuoteEvidence) -> bool:
    """Only cite the active chunk that contains this actual OHLC row."""
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 5 or cells[0] != quote.trade_date.isoformat():
            continue
        try:
            if all(Decimal(cells[i]) == Decimal(getattr(quote, name))
                   for i, name in enumerate(_COLUMNS[:4], 1)):
                return True
        except InvalidOperation:
            continue
    return False


async def resolve(
    index: DailyQuoteIndex,
    storage: StorageBackend,
    collection: CollectionInfo,
    intent: QuoteIntent,
) -> QuoteResolution:
    """Check current document state before projecting exact data into a normal citation."""
    try:
        evidence = await asyncio.to_thread(index.get, intent)
    except sqlite3.Error:
        return QuoteResolution(intent, None, SearchDegradation(
            code="daily_quote_document_unavailable", severity="warning",
            detail="The configured quote snapshot is unavailable.",
        ))
    if evidence is None:
        return QuoteResolution(intent, None, SearchDegradation(
            code="daily_quote_not_found", severity="info",
            detail="No exact daily quotation for the requested security, date and field in this snapshot.",
        ))
    lineage = await storage.get_lineage_by_external_id(collection.collection_id, evidence.document_id)
    if lineage is not None and not lineage.is_deleted:
        chunks = await storage.get_active_chunks_for_lineage(lineage.lineage_id)
        now = datetime.now(UTC)
        for chunk in chunks:
            if (chunk.modality != "text" or chunk.valid_from > now
                    or (chunk.valid_to is not None and chunk.valid_to <= now)
                    or not matches_quote_text(chunk.text_content, evidence)):
                continue
            row = evidence
            value_labels = {
                "open": "开盘价", "close": "收盘价", "high": "最高价", "low": "最低价",
                "volume_lots": "成交量（手）", "volume_shares": "成交量（股）",
                "amount_cny": "成交额（元）", "change_pct": "涨跌幅（%）",
            }
            requested = (f"{value_labels[row.requested_field]}：{row.requested_value}。"
                         if row.requested_field != "all" else "")
            extra = "；".join(f"{value_labels[field]}：{getattr(row, field)}"
                             for field in _COLUMNS[4:] if getattr(row, field) is not None)
            text = (
                f"{row.name}（{row.code}.{row.exchange.upper()}）{row.trade_date}，人民币未复权日线。"
                f"{requested}\n"
                f"开盘 {row.open}；收盘 {row.close}；最高 {row.high}；最低 {row.low}。{extra}\n"
                f"来源：{row.source} {row.source_url}"
            )
            return QuoteResolution(intent, SearchHit(
                chunk=chunk.model_copy(update={"text_content": text}),
                rrf_score=0.0, final_score=1.0, context_envelope=text, daily_quote=row,
            ), None)
    return QuoteResolution(intent, None, SearchDegradation(
        code="daily_quote_document_unavailable", severity="warning",
        detail="The quote row has no matching, active source document in this knowledge base.",
    ))
