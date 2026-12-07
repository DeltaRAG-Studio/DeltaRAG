"""Add links to public copies of issuer filings, without changing any indexed financial card."""
from __future__ import annotations

import argparse
import html
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from collect_ashare_history import CUTOFF, PERIODS, read_rows, save, sha, write_rows

HOST = "https://vip.stock.finance.sina.com.cn"
CATEGORIES = {"03-31": "yjdbg", "06-30": "zqbg", "09-30": "sjdbg", "12-31": "ndbg"}
LINK = re.compile(
    r'(20\d{2}-\d{2}-\d{2})\s*(?:&nbsp;\s*)*'
    r'<a\b[^>]+href=["\'](/corp/view/vCB_AllBulletinDetail\.php\?[^"\']+)["\'][^>]*>'
    r'([^<]+)</a>', re.IGNORECASE,
)


def scan(client, cache, code, ending, cards):
    listing = f"{HOST}/corp/go.php/vCB_Bulletin/stockid/{code}/page_type/{CATEGORIES[ending]}.phtml"
    cached = cache / f"{code}-{ending}.html"
    if not cached.exists():
        r = client.get(listing)
        r.raise_for_status()
        cached.write_bytes(r.content)
    raw = cached.read_bytes()
    encoding = "utf-8" if b'charset=utf-8' in raw[:6000].lower() else "gb18030"
    links = []
    for published, path, label in LINK.findall(raw.decode(encoding, errors="replace")):
        params = parse_qs(urlsplit(html.unescape(path)).query)
        if params.get("stockid") == [code] and params.get("id", [""])[0].isdigit():
            links.append((published, urljoin(HOST, html.unescape(path)), html.unescape(label).strip()))
    if not links:
        raise ValueError("no filing index entries")
    for card in cards:
        period = card["period"]
        year, pattern, _ = PERIODS[period]
        prefix = year[:4] + "年"
        # Do not mistake summaries, excerpts, annual general meetings or unrelated PDFs for filings.
        extra = re.compile(r"摘要|取消|撤回|英文|提示性公告|会议|说明|ESG|差错|事后审核|问询")
        matches = [(day, link, label) for day, link, label in links
                   if period < day <= CUTOFF and not extra.search(label)
                   and re.search(prefix + r"\s*" + pattern + r"(?:\s*[（(][^）)]*[）)])?$", label)]
        if matches:
            # Prefer the initial dated disclosure instead of a later post-cutoff correction.
            day, link, label = min(matches, key=lambda item: item[0])
            yield {"_id": card["_id"], "code": code, "period": period, "publication_date": day,
                   "filing_copy_url": link, "listing_url": listing, "filing_title": label}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--history", type=Path, required=True)
    args = p.parse_args()
    cache = args.history / "raw/sina_filing_indexes"
    cache.mkdir(parents=True, exist_ok=True)
    docs = read_rows(args.history / "reports_increment.jsonl")
    pending = defaultdict(list)
    for d in docs:
        if not d["source_url"]:
            pending[d["companies"][0], d["period"][5:]].append(d)
    found, errors = [], {}
    with httpx.Client(timeout=10, follow_redirects=True) as client, ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {(code, end): pool.submit(lambda c, e, ds: list(scan(client, cache, c, e, ds)), code, end, cards)
                for (code, end), cards in sorted(pending.items())}
        for i, (key, job) in enumerate(jobs.items(), 1):
            try:
                found.extend(job.result())
            except (httpx.HTTPError, ValueError) as exc:
                errors["/".join(key)] = str(exc)
            if i % 100 == 0:
                print(f"{i}/{len(jobs)} lists checked", flush=True)
    found.sort(key=lambda item: item["_id"])
    assert len(found) == len({item["_id"] for item in found})
    out = args.history / "report_filing_copies.jsonl"
    write_rows(out, found)
    result = {"financial_cards": len(docs), "cninfo_pdf_urls": sum(bool(r["source_url"]) for r in docs),
              "supplemental_filing_copy_urls": len(found), "missing_by_period": dict(Counter(
                  d["period"] for d in docs if not d["source_url"]
                  and d["_id"] not in {item["_id"] for item in found})),
              "unavailable_listing_pages": errors, "sha256": {out.name: sha(out)}}
    save(args.history / "report_filing_copies_manifest.json", result)
    print({key: val for key, val in result.items() if key != "unavailable_listing_pages"}, flush=True)


if __name__ == "__main__":
    main()
