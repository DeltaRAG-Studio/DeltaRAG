"""Supplement sparse historical months with public issuer-news archive pages."""
from __future__ import annotations

import argparse
import hashlib
import html
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from collect_ashare_history import read_rows, save, sha, write_rows
from collect_ashare_news_bodies import HOSTS
from collect_ashare_sina_supplement import HEAD, PAGES, ROW


def select_for_full_body(rows):
    """Keep all scarce first-year entries and balance the remainder across issuers and months."""
    by_month = defaultdict(list)
    for r in rows:
        by_month[r["published"][:7]].append(r)
    for month, items in sorted(by_month.items()):
        if month < "2025":
            yield from items
            continue
        seen = Counter()
        for _ in range(min(55 if month < "2025-10" else 36, len(items))):
            picked = min(items, key=lambda r: (seen[r["companies"][0]], r["published"], r["_id"]))
            seen[picked["companies"][0]] += 1
            yield picked
            items.remove(picked)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--existing", nargs="+", type=Path, required=True)
    p.add_argument("--prior-cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pages", type=int, default=30)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    raw = a.out / "issuer_pages"
    raw.mkdir(exist_ok=True)
    existing = [r for f in a.existing for r in read_rows(f) if r["kind"] == "news"]
    old_urls = {d["source_url"] for d in existing}
    sizes = Counter((c, d["published"][:7]) for d in existing for c in d["companies"])

    def handle(client, company):
        code, name = company["code"], company["name"]
        symbol = company["exchange"] + code
        hits, errors, prior = defaultdict(dict), [], set()
        done = 0
        oldest = None
        cached = sorted(a.prior_cache.glob(f"{code}-*.html"))
        # Inspect old caches first. For issuers without a cache, start shallow.
        limit = a.pages if cached else min(a.pages, 6)
        for page in range(1, limit + 1):
            if page > 16 and oldest and oldest > "2026-04-30":
                break
            file = f"{code}-{page:02d}.html"
            url = HEAD + symbol + ".phtml" if page == 1 else str(httpx.URL(
                PAGES, params={"symbol": symbol, "Page": page},
            ))
            try:
                if (a.prior_cache / file).is_file():
                    content = (a.prior_cache / file).read_bytes()
                elif (raw / file).is_file():
                    content = (raw / file).read_bytes()
                else:
                    time.sleep(0.25)
                    response = client.get(url)
                    response.raise_for_status()
                    content = response.content
                    if b"aliyun_waf" in content[:7000]:
                        errors.append("challenge")
                        break
                    (raw / file).write_bytes(content)
            except httpx.HTTPError as e:
                errors.append(str(e)[:240])
                break
            done += 1
            lines = ROW.findall(content.decode("gb18030", errors="replace"))
            urls = {r[2] for r in lines}
            if not lines or urls == prior:
                break
            prior = urls
            oldest = min(q[0] for q in lines)
            for day, clock, link, label in lines:
                if not "2024-01-01" <= day <= "2026-12-07":
                    continue
                when = day[:7]
                limit_per_month = 14 if when < "2025-10" else 6
                if len(hits[when]) + sizes[code, when] >= limit_per_month:
                    continue
                src = html.unescape(link).split("?", 1)[0].replace("http://", "https://", 1)
                title = " ".join(html.unescape(re.sub(r"<[^>]*>", "", label)).split())
                if (urlsplit(src).hostname not in HOSTS or src in old_urls or "/aiassist/" in src
                        or not title or title.endswith(("…", "...", "公告"))
                        or not (name in title or re.search(rf"(?<!\d){code}(?!\d)", title))):
                    continue
                news_id = "news:" + hashlib.sha256(src.encode()).hexdigest()[:20]
                hits[when][src] = {
                    "_id": news_id, "kind": "news", "source_url": src, "title": title,
                    "published": day, "publication_time": f"{day}T{clock}:00+08:00", "companies": [code],
                    "listing_urls": [url], "representation": "publisher_headline",
                    "text": f"来源条目日期：{day}\n提及企业：{name}（{code}）\n新闻标题索引：{title}",
                }
            if oldest < "2024-01-01":
                break
        return [d for sub in hits.values() for d in sub.values()], {"code": code, "pages": done, "oldest": oldest,
                                                                   "errors": errors}

    companies = read_rows(a.base / "companies.jsonl")
    with httpx.Client(timeout=6, headers={"User-Agent": "DeltaRAGResearch/1.0"}) as client:
        robots = client.get("https://vip.stock.finance.sina.com.cn/robots.txt")
        if robots.status_code not in (200, 404, 410) or re.search(r"(?im)^\s*Disallow:\s*/(?:corp|\s*$)", robots.text):
            raise RuntimeError("archive listing is not available for automated discovery")
        output, log = {}, []
        with ThreadPoolExecutor(max_workers=6) as pool:
            for docs, src in pool.map(lambda c: handle(client, c), companies):
                log.append(src)
                for d in docs:
                    if d["source_url"] in output:
                        x = output[d["source_url"]]
                        x["companies"] = sorted(set(x["companies"] + d["companies"]))
                        x["listing_urls"] = sorted(set(x["listing_urls"] + d["listing_urls"]))
                    else:
                        output[d["source_url"]] = d
                if len(log) % 25 == 0:
                    print(f"{len(log)}/{len(companies)} issuers; {len(output)} additional news links", flush=True)
    rows = sorted(output.values(), key=lambda d: (d["published"], d["_id"]))
    path = a.out / "news_discovered.jsonl"
    write_rows(path, rows)
    selected_path = a.out / "news_selected.jsonl"
    selected = list(select_for_full_body(rows))
    write_rows(selected_path, selected)
    save(a.out / "discovery_manifest.json", {
        "selected_for_body_extraction": len(selected),
        "selected_sha256": sha(selected_path),
        "discovered": len(rows), "months": dict(sorted(Counter(r["published"][:7] for r in rows).items())),
        "coverage": log, "sha256": sha(path),
    })


if __name__ == "__main__":
    main()
