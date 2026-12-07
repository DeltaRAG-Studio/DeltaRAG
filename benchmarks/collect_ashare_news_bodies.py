"""Enrich local A-share news records from publisher HTML (never from benchmark questions)."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from collect_ashare_history import read_rows, save, sha, write_rows

HOSTS = frozenset({
    "finance.sina.com.cn", "tech.sina.com.cn", "cj.sina.cn", "cj.sina.com.cn",
    "wap.cj.sina.cn", "epaper.stcn.com", "www.stcn.com", "news.d1cm.com", "daily.hstong.com",
})
AGENT = "DeltaRAGResearch"
SELECTORS = (
    "#artibody", "#article_content article", "#article_content .article", "article[itemprop=articleBody]",
    "[itemprop=articleBody]", "#article", "#ozoom", "#newCont", ".detail-content", ".news-detail-content",
    ".news-content", ".content-article", ".post-content", ".article-body", ".article-content",
)
STOP = re.compile(r"^(?:海量资讯|责任编辑[：:]|特别声明[：:]|新浪财经APP|股市有风险|免责声明[：:]|（文章来源[：:]|扫描二维码|本文转自[：:])")
WAF = ("aliyun_waf", "acw_sc__v2", "captcha-container", "antibot", "访问验证")
DAY = re.compile(r"(20\d\d)[年-](\d{1,2})[月-](\d{1,2})")
NORM = re.compile(r"[\W_]+", re.UNICODE)


def allowed_url(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in HOSTS and not p.username and not p.password and p.port in (None, 443)


def parse_body(raw, expected_day, url):
    if any(token in raw[:9000].lower().decode("ascii", errors="ignore") for token in WAF):
        return None, "challenge"
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup.select("script, style, noscript, iframe, nav, aside, footer, img, .appendQr, .article-keywords"):
        tag.decompose()
    stamp = soup.select_one('meta[property="article:published_time"], meta[name="pubdate"], meta[name="publishdate"], meta[itemprop=datePublished]')
    if stamp and (m := DAY.search(str(stamp.get("content", "")))):
        try:
            observed = date(*map(int, m.groups())).isoformat()
        except ValueError:
            return None, "invalid_publisher_date"
        if observed != expected_day:
            return None, "date_mismatch"
    title = soup.select_one('meta[property="og:title"]')
    actual_title = (title.get("content") or "").strip() if title else ""
    if not actual_title and soup.h1:
        actual_title = soup.h1.get_text(" ", strip=True)
    for selector in SELECTORS:
        block = soup.select_one(selector)
        if block is None:
            continue
        ps = block.select("p")
        lines = []
        for el in ps or [block]:
            for line in el.get_text("\n" if not ps else "", strip=True).splitlines():
                line = " ".join(line.split())
                if len(line) > 7 and not STOP.search(line):
                    lines.append(line)
        body = "\n\n".join(dict.fromkeys(lines)).strip()
        flash = "/7x24/" in url
        if len(NORM.sub("", body)) < (28 if flash else 55) or not re.search(r"[\u4e00-\u9fff]", body):
            continue
        if not flash and NORM.sub("", body) == NORM.sub("", actual_title):
            continue
        return {"body": body, "publisher_title": actual_title, "selector": selector,
                "body_sha256": hashlib.sha256(body.encode()).hexdigest()}, "body"
    return None, "no_verified_body"


class Fetcher:
    def __init__(self, client, workers):
        self.client = client
        self.queues = {host: asyncio.Semaphore(workers) for host in HOSTS}
        self.policies = {}
        self.robots_lock = {h: asyncio.Lock() for h in HOSTS}
        self.pause = {}

    async def permission(self, url):
        host = urlsplit(url).hostname
        async with self.robots_lock[host]:
            if host not in self.policies:
                r = await self.client.get(f"https://{host}/robots.txt", follow_redirects=False)
                if r.status_code in {401, 403, 429, 503}:
                    self.policies[host] = False
                elif r.status_code == 200 and re.search(r"(?im)^\s*user-agent\s*:", r.text):
                    matcher = RobotFileParser()
                    matcher.parse(r.text.splitlines())
                    self.policies[host] = matcher
                else:
                    self.policies[host] = True
        policy = self.policies[host]
        return (policy.can_fetch(AGENT, url) if isinstance(policy, RobotFileParser) else policy)

    async def get(self, url):
        for _ in range(5):
            if not allowed_url(url) or not await self.permission(url):
                return None, url, "robots_or_unapproved_host"
            host = urlsplit(url).hostname
            async with self.queues[host]:
                if self.pause.get(host, 0) > asyncio.get_running_loop().time():
                    return None, url, "rate_limited"
                await asyncio.sleep(0.18)
                async with self.client.stream("GET", url) as response:
                    if response.is_redirect and response.headers.get("location"):
                        url = urljoin(url, response.headers["location"])
                        continue
                    if response.status_code in (429, 503):
                        self.pause[host] = asyncio.get_running_loop().time() + 120
                    if response.status_code != 200:
                        return None, url, f"http_{response.status_code}"
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > 2_500_000:
                            return None, url, "response_too_large"
                    return bytes(data), url, "downloaded"
        return None, url, "redirect_limit"


async def collect(args):
    args.out.mkdir(parents=True, exist_ok=True)
    cache = args.out / "body_checks"
    cache.mkdir(exist_ok=True)
    docs = {}
    for path in args.input:
        for d in read_rows(path):
            if d["kind"] == "news" and args.start <= d["published"] <= args.end:
                docs.setdefault(d["source_url"], d)
    async with httpx.AsyncClient(timeout=httpx.Timeout(9), headers={"User-Agent": AGENT + "/1.0"},
                                 limits=httpx.Limits(max_connections=24, max_keepalive_connections=16)) as client:
        fetch = Fetcher(client, args.per_host)
        dates = Counter(d["published"][:7] for d in docs.values())

        async def one(doc):
            url = doc["source_url"]
            p = cache / (hashlib.sha256(url.encode()).hexdigest() + ".json")
            if p.is_file():
                return {**json.loads(p.read_bytes()), "_id": doc["_id"], "published": doc["published"]}
            item = {"_id": doc["_id"], "source_url": url, "published": doc["published"]}
            try:
                raw, final, reason = await fetch.get(url)
                body, reason = parse_body(raw, doc["published"], final) if raw else (None, reason)
                item |= {"status": reason, "resolved_url": final, **(body or {})}
            except (httpx.HTTPError, ValueError) as exc:
                item["status"] = type(exc).__name__
            if item["status"] not in {"rate_limited", "http_429", "http_503", "ReadTimeout", "PoolTimeout"}:
                save(p, item)
            return item

        ranked = sorted(docs.values(), key=lambda r: (dates[r["published"][:7]], r["published"], r["_id"]))
        results = []
        for i in range(0, len(ranked), 48):
            results.extend(await asyncio.gather(*(one(d) for d in ranked[i:i+48])))
            if i % 240 == 0:
                print(f"{len(results)}/{len(ranked)} checked: {dict(Counter(r['status'] for r in results))}", flush=True)
    bodies = [a for a in results if a["status"] == "body"]
    write_rows(args.out / "body_index.jsonl", bodies)
    write_rows(args.out / "body_coverage.jsonl", [{k: v for k, v in r.items() if k != "body"} for r in results])
    save(args.out / "body_manifest.json", {
        "urls_checked": len(results), "body_count": len(bodies),
        "statuses": dict(Counter(r["status"] for r in results)),
        "body_by_month": dict(sorted(Counter(r["published"][:7] for r in bodies).items())),
        "sha256": sha(args.out / "body_index.jsonl"),
    })


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", nargs="+", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--start", default="2024-01-01")
    p.add_argument("--end", default="2026-12-07")
    p.add_argument("--per-host", type=int, choices=range(1, 9), default=6)
    asyncio.run(collect(p.parse_args()))


if __name__ == "__main__":
    main()
