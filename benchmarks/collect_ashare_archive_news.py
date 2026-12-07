"""Scan Securities Times digital-edition tables of contents for dated A-share headlines."""
from __future__ import annotations

import argparse
import hashlib
import html
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin

import httpx
from collect_ashare_history import START, read_rows, request, save, sha, write_rows

PAPER = "https://epaper.stcn.com/"
SECTIONS = re.compile(r'<dt id="([A-Z]\d+)">(.+?)</dt>\s*<dd\b[^>]*>(.*?)</dd>', re.DOTALL)
ARTICLE = re.compile(r'<a\b[^>]*href=["\']([^"\']*/con/[^"\']*/content_\d+\.html)["\'][^>]*>(.*?)</a>', re.DOTALL)
TOPICS = {
    "业绩": "业绩|财报|盈利|营收|净利润|亏损", "投融资": "投资|收购|并购|融资|再融资|重组",
    "股东回报": "分红|派息|回购", "订单经营": "中标|订单|项目|合同|投产|扩产",
    "产品技术": "新品|专利|芯片|研发|发布|产能|技术", "市场治理": "涨停|减持|增持|治理|调研",
}


def clean(txt):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", txt)).split())


def from_page(body, listing, on_day, companies, expr):
    rows = {}
    for section_id, heading, links in SECTIONS.findall(body):
        label = clean(heading)
        if not section_id.startswith("A") or re.search(r"信息披露|广告", label):
            continue
        for href, raw in ARTICLE.findall(links):
            title = clean(raw)
            if len(title) < 6 or re.search(r"公告摘要|提示性公告|招股说明书", title):
                continue
            url = urljoin(listing, href)
            if not url.startswith(f"{PAPER}con/{on_day[:7].replace('-', '')}/{on_day[-2:]}/"):
                continue
            text_key = re.sub(r"\s+", "", title)
            names = set(expr.findall(text_key))
            codes = sorted({code for code, row in companies.items() if row["name"] in names})
            if not codes:
                continue
            tags = [tag for tag, pattern in TOPICS.items() if re.search(pattern, title)]
            d_id = "news:" + hashlib.sha256(url.encode()).hexdigest()[:20]
            named = "、".join(f"{companies[c]['name']}（{c}）" for c in codes)
            rows[d_id] = {"_id": d_id, "kind": "news", "title": title, "published": on_day,
                          "section": label, "source_url": url, "listing_urls": [listing],
                          "companies": codes, "topics": tags, "representation": "publisher_headline",
                          "text": f"日期：{on_day}\n来源：证券时报电子报\n企业：{named}\n"
                                  f"主题：{'、'.join(tags) or '公司动态'}\n新闻标题索引：{title}"}
    return list(rows.values())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--workers", type=int, default=6)
    a = p.parse_args()
    companies = {r["code"]: r for r in read_rows(a.base / "companies.jsonl")}
    expr = re.compile("|".join(re.escape(n) for n in sorted(
        {r["name"] for r in companies.values()}, key=len, reverse=True)))
    folder = a.out / "raw/news"
    folder.mkdir(parents=True, exist_ok=True)
    since = date.fromisoformat(START)
    # The immediately following window is already present in the baseline.
    end = date(2026, 11, 7)
    days = [(since + timedelta(days=i)).isoformat() for i in range((end - since).days + 1)]
    with httpx.Client(timeout=8, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 DeltaRAG-research/1.0"}) as client:
        def job(day):
            item = folder / f"{day}.json"
            if item.is_file():
                import json

                return json.loads(item.read_bytes())
            y, m, d = day.split("-")
            url = f"{PAPER}col/{y}{m}/{d}/node_A001.html"
            try:
                st = request(client, url, folder / f"{day}.html").decode("utf-8", "replace")
                if not SECTIONS.search(st):
                    return {"date": day, "status": "unexpected_page"}
                data = {"date": day, "status": "issue",
                        "rows": from_page(st, url, day, companies, expr)}
            except httpx.HTTPStatusError as exc:
                data = {"date": day, "status": f"http_{exc.response.status_code}"}
            except httpx.TransportError as exc:
                return {"date": day, "status": "transport_failure", "error": str(exc)}
            finally:
                time.sleep(0.44)
            save(item, data)
            return data
        results = []
        with ThreadPoolExecutor(max_workers=a.workers) as pool:
            for i, task in enumerate(pool.map(job, days), 1):
                results.append(task)
                if i % 100 == 0:
                    print(f"{i}/{len(days)} calendar days attempted", flush=True)
    docs = {r["_id"]: r for row in results for r in row.get("rows", [])}
    rows = sorted(docs.values(), key=lambda r: (r["published"], r["_id"]))
    path = a.out / "news_increment.jsonl"
    write_rows(path, rows)
    months = dict(sorted(Counter(r["published"][:7] for r in rows).items()))
    manifest = {"requested_window": [START, end.isoformat()], "new_documents": len(rows),
                "companies": len({c for r in rows for c in r["companies"]}),
                "issue_status": dict(Counter(r["status"] for r in results)),
                "documents_by_month": months, "months_without_accepted_news": sorted(
                    {r[:7] for r in days} - months.keys()),
                "non_issue_days": [r for r in results if r["status"] != "issue"],
                "sha256": {path.name: sha(path)}}
    save(a.out / "news_manifest.json", manifest)
    print({k: v for k, v in manifest.items() if k != "non_issue_days"}, flush=True)


if __name__ == "__main__":
    main()
