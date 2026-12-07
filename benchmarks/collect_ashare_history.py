"""Acquire additive A-share history for a fixed universe and a frozen base snapshot."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

START = "2024-01-01"
CUTOFF = "2026-12-07"
SEC_LIST = "https://www.cninfo.com.cn/new/data/szse_stock.json"
NOTICES = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
PDF = "https://static.cninfo.com.cn/"
FIN = "https://datacenter-web.eastmoney.com/api/data/v1/get"
SINA = "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20kl=/CN_MarketDataService.getKLineData"
PERIODS = {
    f"{year}-{ending}": (f"{year}年{label}", pattern, f"category_{category}_szsh;")
    for year in (2024, 2025, 2026)
    for ending, label, pattern, category in (
        ("03-31", "第一季度报告", r"(?:第?一季度|第一季)报告", "yjdbg"),
        ("06-30", "半年度报告", r"(?:半年度|半年|中期)报告", "bndbg"),
        ("09-30", "第三季度报告", r"(?:第?三季度|第三季)报告", "sjdbg"),
        ("12-31", "年度报告", r"(?:年度|年)报告", "ndbg"),
    )
    if f"{year}-{ending}" < CUTOFF
}
METRICS = {
    "TOTAL_OPERATE_INCOME": "营业总收入（元）",
    "PARENT_NETPROFIT": "归属于母公司股东的净利润（元）",
    "YSTZ": "营业总收入同比（%）", "SJLTZ": "归母净利润同比（%）",
    "BASIC_EPS": "基本每股收益（元/股）", "WEIGHTAVG_ROE": "加权平均净资产收益率（%）",
    "MGJYXJJE": "每股经营活动现金流量净额（元/股）",
}
OHLC = ("open", "close", "high", "low")


def read_rows(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_rows(path, rows):
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def request(client, base, cache, *, params=None, data=None):
    if cache.is_file():
        return cache.read_bytes()
    for attempt in range(3):
        try:
            r = client.request("POST" if data is not None else "GET", base,
                               params=params, data=data)
            r.raise_for_status()
            cache.write_bytes(r.content)
            return r.content
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 429:
                raise
            if attempt == 2:
                raise
            time.sleep(0.7 * (attempt + 1))
    raise AssertionError


def chunks(seq, size):
    return [seq[i:i + size] for i in range(0, len(seq), size)]


def stock_history(client, out, company):
    code = company["code"]
    params = {"symbol": company["exchange"] + code, "scale": "240", "ma": "no", "datalen": "1023"}
    fname = out / "raw/price" / f"{code}.jsonp"
    raw = request(client, SINA, fname, params=params).decode("utf-8")
    rows = json.JSONDecoder().raw_decode(raw[raw.index("[{"):])[0]
    source = str(httpx.URL(SINA, params=params))
    seq = []
    for r in rows:
        if not START <= r["day"] <= CUTOFF:
            continue
        o, c, hi, lo = [Decimal(r[k]) for k in OHLC]
        if not 0 < lo <= min(o, c) <= max(o, c) <= hi:
            raise ValueError(f"invalid OHLC for {code} {r['day']}")
        seq.append({
            "code": code, "exchange": company["exchange"], "date": r["day"],
            "adjustment": "none", **{k: r[k] for k in OHLC},
            "volume_shares": r.get("volume"), "source": "新浪财经", "source_url": source,
        })
    if not seq or len(seq) != len({r["date"] for r in seq}):
        raise ValueError(f"invalid range for {code}")
    return seq


def price_docs(rows, companies):
    grouped = defaultdict(list)
    for r in rows:
        d = date.fromisoformat(r["date"])
        monday = (d - timedelta(days=d.weekday())).isoformat()
        grouped[(r["code"], monday)].append(r)
    for (code, monday), items in sorted(grouped.items()):
        title = f"{companies[code]['name']}（{code}）日线股价／{monday} 起"
        dates = [row["date"] for row in items]
        lines = ["人民币，未复权。列：交易日 | 开盘价 | 收盘价 | 最高价 | 最低价 | 成交量（股）。"]
        for r in items:
            lines.append(" | ".join([r["date"], *(r[k] for k in OHLC), r["volume_shares"] or ""]))
        yield {"_id": f"price:{code}:{monday}", "kind": "price", "companies": [code],
               "title": title, "published": dates[-1], "trade_dates": dates,
               "source_url": items[0]["source_url"], "text": "\n".join(lines)}


def prices(client, base, out, companies):
    raw = out / "raw/price"
    raw.mkdir(parents=True, exist_ok=True)
    existing = {(r["code"], r["date"]): r for r in read_rows(base / "prices.jsonl")}
    base_docs = {r["_id"] for r in read_rows(base / "price_docs.jsonl")}
    errors, overlap, mismatches, new = {}, 0, [], []
    def job(company):
        try:
            return stock_history(client, out, company), None
        except (ValueError, httpx.HTTPError) as err:
            return [], str(err)
        finally:
            time.sleep(0.23)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for code, (rows, err) in zip(companies, pool.map(job, companies.values()), strict=True):
            if err:
                errors[code] = err
            for row in rows:
                key = (code, row["date"])
                if key not in existing:
                    new.append(row)
                    continue
                overlap += 1
                if any(Decimal(row[k]) != Decimal(existing[key][k]) for k in OHLC):
                    mismatches.append({"code": code, "date": row["date"]})
    new.sort(key=lambda r: (r["code"], r["date"]))
    docs = list(price_docs(new, companies))
    assert not base_docs.intersection(r["_id"] for r in docs), "refusing overlapping price weeks"
    write_rows(out / "prices_increment.jsonl", new)
    write_rows(out / "price_docs_increment.jsonl", docs)
    data = {
        "window": [START, CUTOFF], "new_bars": len(new), "new_week_documents": len(docs),
        "companies": len({r["code"] for r in new}), "baseline_overlap_rows": overlap,
        "overlap_ohlc_mismatches": mismatches, "errors": errors,
        "increment_quarters": dict(sorted(Counter(
            r["date"][:4] + "Q" + str((int(r["date"][5:7]) + 2) // 3) for r in new
        ).items())),
        "sha256": {f: sha(out / f) for f in ("prices_increment.jsonl", "price_docs_increment.jsonl")},
    }
    save(out / "prices_manifest.json", data)
    print(json.dumps(data, ensure_ascii=False), flush=True)


def notice_batch(client, out, orgs, period, ids):
    _, pattern, category = PERIODS[period]
    pg_dir = out / "raw/disclosures"
    name = f"{period}-{ids[0]}-{len(ids)}.json"
    # Ask each period separately because the upstream listing is capped at 30 rows.
    lower = (date.fromisoformat(period) + timedelta(days=1)).isoformat()
    upper = min(CUTOFF, (date.fromisoformat(period) + timedelta(days=128 if period.endswith("12-31")
                                                                else 70)).isoformat())
    form = {"pageNum": 1, "pageSize": 30, "column": "szse", "tabName": "fulltext",
            "category": category, "seDate": f"{lower}~{upper}",
            "stock": ";".join(f"{code},{orgs[code]}" for code in ids)}
    data = json.loads(request(client, NOTICES, pg_dir / name, data=form))
    time.sleep(0.16)
    rows = data.get("announcements") or []
    if int(data.get("totalRecordNum") or 0) > len(rows):
        if len(ids) == 1:
            raise ValueError(f"truncated disclosures {period} {ids}")
        middle = len(ids) // 2
        return notice_batch(client, out, orgs, period, ids[:middle]) | notice_batch(
            client, out, orgs, period, ids[middle:]
        )
    year = int(period[:4])
    chosen = {}
    for row in sorted(rows, key=lambda r: (r.get("adjunctUrl") or "", str(r["announcementId"]))):
        if row["secCode"] not in ids:
            continue
        title = re.sub(r"[\s_]+", "", html.unescape(re.sub(r"<[^>]+>", "", row["announcementTitle"])))
        if re.search(r"摘要|英文|取消|更正公告|修订说明|审计报告|报告的|提示性公告", title):
            continue
        target = re.search(r"finalpage/(\d{4}-\d{2}-\d{2})/\d+\.pdf$", row.get("adjunctUrl", ""), re.IGNORECASE)
        if not target or target[1] > CUTOFF or not re.search(pattern, title):
            continue
        years_in_title = {int(x) for x in re.findall(r"(?<!\d)(20\d{2})年", title)}
        if years_in_title and year not in years_in_title:
            continue
        chosen[row["secCode"]] = {
            "original_title": row["announcementTitle"], "source_url": PDF + row["adjunctUrl"],
            "published": target[1], "announcement_id": row["announcementId"],
        }
    return chosen


def fin_batch(client, out, period, ids):
    folder = out / "raw/financials"
    filt = ",".join(f'"{code}"' for code in ids)
    params = {
        "reportName": "RPT_LICO_FN_CPD", "pageNumber": 1, "pageSize": 100,
        "columns": ",".join(("SECURITY_CODE", "REPORTDATE", "UPDATE_DATE", *METRICS)),
        "filter": f"(REPORTDATE='{period}')(SECURITY_CODE in ({filt}))",
    }
    data = json.loads(request(client, FIN, folder / f"{period}-{ids[0]}.json", params=params))
    if not data.get("success"):
        raise ValueError(f"invalid financial response {period} {ids[0]}: {data.get('message')}")
    return {r["SECURITY_CODE"]: r for r in (data.get("result") or {}).get("data", [])
            if r["REPORTDATE"][:10] == period and r["UPDATE_DATE"][:10] <= CUTOFF}


def reports(client, base, out, companies):
    for folder in ("disclosures", "financials"):
        (out / "raw" / folder).mkdir(parents=True, exist_ok=True)
    seed = {(r["companies"][0], r["period"]) for r in read_rows(base / "corpus.jsonl")
            if r["kind"] == "report"}
    path = out / "raw/disclosures/stock.json"
    orgs = {r["code"]: r["orgId"] for r in json.loads(request(client, SEC_LIST, path))["stockList"]}
    ur = {p: sorted(c for c in companies if (c, p) not in seed) for p in PERIODS}
    pj = [(p, group) for p, codes in ur.items() for group in chunks(codes, 9)]
    fj = [(p, group) for p, codes in ur.items() for group in chunks(codes, 38)]
    source, metrics, errors = {}, {}, {}
    with ThreadPoolExecutor(max_workers=4) as pool_notice, ThreadPoolExecutor(max_workers=2) as pool_fin:
        pj = {(p, ids[0]): pool_notice.submit(notice_batch, client, out, orgs, p, ids) for p, ids in pj}
        fj = {(p, ids[0]): pool_fin.submit(fin_batch, client, out, p, ids) for p, ids in fj}
        for label, jobs, target in (("notice", pj, source), ("metrics", fj, metrics)):
            for (p, first), future in jobs.items():
                try:
                    target.update({(c, p): r for c, r in future.result().items()})
                except (ValueError, httpx.HTTPError) as e:
                    errors[f"{label}:{p}:{first}"] = str(e)
    rows = []
    coverage = {}
    for p, codes in ur.items():
        selected = []
        for c in codes:
            primary, financial = source.get((c, p)), metrics.get((c, p))
            if not primary and not financial:
                continue
            values = {label: financial[k] for k, label in METRICS.items()
                      if financial and financial.get(k) is not None}
            title = f"{companies[c]['name']}（{c}）{PERIODS[p][0]}"
            text = "\n".join([f"报告期末：{p}", "统计口径：本会计年度年初至报告期末累计。"]
                             + [f"{k}：{v}" for k, v in values.items()])
            financial_url = str(httpx.URL(FIN, params={"reportName": "RPT_LICO_FN_CPD",
                                                       "columns": "ALL",
                                                       "filter": f"(REPORTDATE='{p}')(SECURITY_CODE='{c}')"}))
            row = {"_id": f"report:{c}:{p}", "kind": "report", "title": title, "text": text,
                   "companies": [c], "period": p, "published": None, "source_url": None,
                   "metrics_update_date": financial["UPDATE_DATE"][:10] if financial else None,
                   "financial_data_url": financial_url if financial else None,
                   "card_metrics": values, **(primary or {})}
            rows.append(row)
            selected.append(row)
        coverage[p] = {"expected_increments": len(codes), "new_docs": len(selected),
                       "filing_urls": sum(bool(r["source_url"]) for r in selected),
                       "metric_cards": sum(bool(r["card_metrics"]) for r in selected),
                       "missing_docs": sorted(set(codes) - {r["companies"][0] for r in selected})}
    target = out / "reports_increment.jsonl"
    write_rows(target, rows)
    data = {"coverage": coverage, "new_documents": len(rows), "error_batches": errors,
            "sha256": {target.name: sha(target)}}
    save(out / "reports_manifest.json", data)
    print(json.dumps(data, ensure_ascii=False), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind", choices=["prices", "reports"])
    p.add_argument("--base", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    companies = {r["code"]: r for r in read_rows(args.base / "companies.jsonl")}
    assert len(companies) == 195
    with httpx.Client(timeout=15, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 DeltaRAG-research/1.0"}) as client:
        {"prices": prices, "reports": reports}[args.kind](client, args.base, args.out, companies)


if __name__ == "__main__":
    main()
