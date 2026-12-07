"""Add archive gaps from public issuer-specific Sina headlines, with a bounded scan."""
from __future__ import annotations

import argparse
import hashlib
import html
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from urllib.parse import urlsplit

import httpx
from collect_ashare_history import read_rows, request, save, sha, write_rows

PAGES = "https://vip.stock.finance.sina.com.cn/corp/view/vCB_AllNewsStock.php"
HEAD = "https://vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllNewsStock/symbol/"
ROW = re.compile(
    r"(20\d{2}-\d{2}-\d{2})(?:&nbsp;|\s)+(\d{2}:\d{2})(?:&nbsp;|\s)+"
    r"<a\b[^>]*?href=['\"]([^'\"]+)['\"][^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL,
)
ALLOWED = ("finance.sina.com.cn", "cj.sina.cn", "wap.cj.sina.cn", "tech.sina.com.cn")


def parsed(rows, code, name, listing):
    output = []
    for day, clock, url, title in rows:
        title = " ".join(html.unescape(re.sub(r"<[^>]+>", "", title)).split())
        url = html.unescape(url).split("?", 1)[0]
        if url.startswith("http://"):
            url = "https://" + url[7:]
        host = urlsplit(url).hostname
        if (host not in ALLOWED or "/aiassist/" in url or "..." in title or "…" in title
                or title.endswith("公告") or not (name in title or re.search(rf"(?<!\d){code}(?!\d)", title))
                or not "2025-10-01" <= day <= "2026-11-07"):
            continue
        ident = "news:" + hashlib.sha256(url.encode()).hexdigest()[:20]
        output.append({"_id": ident, "title": title, "kind": "news", "companies": [code],
                       "source_url": url, "published": day,
                       "publication_time": f"{day}T{clock}:00+08:00",
                       "listing_urls": [listing], "representation": "publisher_headline",
                       "text": f"日期：{day}\n企业：{name}（{code}）\n新闻标题索引：{title}"})
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--limit", default=62, type=int)
    p.add_argument("--pages", default=16, type=int)
    a = p.parse_args()
    raw = a.out / "raw/sina_news"
    raw.mkdir(exist_ok=True, parents=True)
    companies = read_rows(a.base / "companies.jsonl")
    fixed = {"603986", "000725", "002371", "688692", "000963", "600276", "920185",
             "600563", "603338", "603233", "688100", "002415"}
    remainder = [r for r in companies if r["code"] not in fixed]
    selection = [r for r in companies if r["code"] in fixed] + Random(931187).sample(
        remainder, min(a.limit - len(fixed), len(remainder)))
    with httpx.Client(timeout=7, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 DeltaRAG-research/1.0"}) as client:
        def job(company):
            code = company["code"]
            symbol = company["exchange"] + code
            collected = defaultdict(dict)
            oldest, prior = None, None
            for page in range(1, a.pages + 1):
                base = HEAD + symbol + ".phtml" if page == 1 else PAGES
                params = None if page == 1 else {"symbol": symbol, "Page": page}
                listing = str(httpx.URL(base, params=params)) if params else base
                try:
                    body = request(client, base, raw / f"{code}-{page:02d}.html",
                                   params=params).decode("gb18030", errors="replace")
                    rows = ROW.findall(body)
                    if not rows or rows == prior:
                        break
                    prior = rows
                    oldest = min(r[0] for r in rows)
                    for r in parsed(rows, code, company["name"], listing):
                        when = r["published"][:7]
                        if len(collected[when]) < 6:
                            collected[when][r["_id"]] = r
                    if oldest < "2025-10-01":
                        break
                except httpx.HTTPError as exc:
                    return collected, {"code": code, "oldest": oldest, "error": type(exc).__name__}
                finally:
                    time.sleep(0.25)
            return collected, {"code": code, "oldest": oldest}
        data = {}
        log = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            for hits, item in pool.map(job, selection):
                log.append(item)
                for bucket in hits.values():
                    data.update(bucket)
                if len(log) % 10 == 0:
                    print(f"{len(log)}/{len(selection)} issuers scanned", flush=True)
    rows = sorted(data.values(), key=lambda r: (r["published"], r["_id"]))
    path = a.out / "news_sina_increment.jsonl"
    write_rows(path, rows)
    meta = {"new_documents": len(rows), "issuers_scanned": log,
            "documents_by_month": dict(sorted(Counter(r["published"][:7] for r in rows).items())),
            "sha256": {path.name: sha(path)}}
    save(a.out / "news_sina_manifest.json", meta)
    print({k: v for k, v in meta.items() if k != "issuers_scanned"}, flush=True)


if __name__ == "__main__":
    main()
