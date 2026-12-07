"""Read-only Studio research catalog. Numbers come from checked-in evidence."""

from __future__ import annotations

import hashlib
import hmac
import json
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from deltarag.engine.benchmark_research_view import project_study
from deltarag.engine.public_transport import PublicHttpsTransport

_ROOT = Path(__file__).resolve().parents[3]
_MANIFEST = _ROOT / "benchmarks" / "fixtures" / "studio-research-manifest.json"
_RECORDED = frozenset(
    {
        "livingdocbench-v1-offline",
        "livingdocbench-acquired-candidates",
        "qasper-parser-stages",
        "qasper-minilm-budget",
        "qasper-mock-budget",
    }
)
_CATALOG = Path(__file__).with_name("benchmark_research_catalog.json")
_SOURCE_HOSTS = frozenset(
    {
        "github.com",
        "aclanthology.org",
        "huggingface.co",
        "arxiv.org",
        "doi.org",
        "nvlpubs.nist.gov",
        "csrc.nist.gov",
        "www.nist.gov",
        "docs.riscv.org",
        "database.ich.org",
    }
)
_MAX_BYTES = 2_000_000
_RELEASE = ("DeltaRAG-Studio", "DeltaRAG", "v0.2.9")


class ResearchError(ValueError):
    status = 409


class EvidenceMismatch(ResearchError):
    pass


class ReleaseUnavailable(ResearchError):
    status = 404


@cache
def _packaged_catalog() -> dict[str, Any]:
    return json.loads(_CATALOG.read_bytes())


def is_recorded_study(dataset: str) -> bool:
    return dataset in _RECORDED


def build_catalog() -> dict[str, Any]:
    studies = []
    for row in _manifest()["studies"]:
        _guard_manifest(row)
        studies.append(_study(row))
    return {"release_tag": _RELEASE[2], "runnable": False, "studies": studies}


def catalog() -> dict[str, Any]:
    stored = _packaged_catalog()
    studies = [
        {key: value for key, value in item.items() if key not in {"columns", "rows"}}
        for item in stored["studies"]
    ]
    return {**stored, "studies": studies}


def _recorded(study_id: str) -> dict[str, Any]:
    for study in _packaged_catalog()["studies"]:
        if study["id"] == study_id:
            return study
    raise ReleaseUnavailable("Unknown research study.")


def replay(study_id: str) -> dict[str, Any]:
    view = _recorded(study_id)
    return {
        "study_id": study_id,
        "verified": True,
        "columns": view["columns"],
        "rows": view["rows"],
    }


def report_meta(study_id: str, report_id: str) -> dict[str, str]:
    for report in _recorded(study_id)["reports"]:
        if report["id"] == report_id:
            return report
    raise ReleaseUnavailable("Unknown research report.")


async def download_verified_report(
    study_id: str, report_id: str, *, client: httpx.AsyncClient | None = None
) -> tuple[bytes, str]:
    meta = report_meta(study_id, report_id)
    url = meta["release_url"]
    owns = client is None
    if client is None:
        client = httpx.AsyncClient(
            transport=PublicHttpsTransport(),
            trust_env=False,
            timeout=httpx.Timeout(20.0),
            follow_redirects=False,
        )
    try:
        body = await _fetch(client, url)
    finally:
        if owns:
            await client.aclose()
    digest = hashlib.sha256(body).hexdigest()
    if not hmac.compare_digest(digest, meta["sha256"]):
        raise EvidenceMismatch("Pinned release bytes do not match the checked-in digest.")
    return body, meta["asset"]


def _manifest() -> dict[str, Any]:
    data = json.loads(_MANIFEST.read_text(encoding="utf-8"))
    release = data.get("release") or {}
    if (release.get("owner"), release.get("repo"), release.get("tag")) != _RELEASE:
        raise ResearchError("Research manifest release pin does not match v0.2.9.")
    if len(json.dumps(data).encode()) > 64_000:
        raise ResearchError("Research manifest is not the tiny bundled catalog.")
    return data


def _guard_manifest(row: dict[str, Any]) -> None:
    if row.get("gold") and row["id"] != "livingdocbench-v1-offline":
        raise ResearchError("Draft or diagnostic evidence cannot be marked gold.")
    if row["id"] == "livingdocbench-acquired-candidates" and row.get("gold"):
        raise ResearchError("Acquired candidates cannot be marked gold.")
    if row.get("semantics") not in {"historical_frozen", "candidate"}:
        raise ResearchError("Research semantics must be historical/frozen or candidate.")


def _safe(rel: str) -> Path:
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".json":
        raise ResearchError("Evidence path is not allowed.")
    if not rel.startswith(("benchmarks/evidence/", "benchmarks/fixtures/", "docs/")):
        raise ResearchError("Evidence path is not allowed.")
    full = (_ROOT / path).resolve()
    if not full.is_relative_to(_ROOT) or not full.is_file():
        raise EvidenceMismatch(rel)
    return full


def _load(rel: str, expected: str) -> Any:
    data = _safe(rel).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(digest, expected.lower()):
        raise EvidenceMismatch(rel)
    return json.loads(data)


def _report_url(path: str) -> str:
    owner, repo, tag = _RELEASE
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{tag}/{quote(path, safe='/')}"


def _blob(rel: str) -> str:
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts or not rel.startswith(("benchmarks/", "docs/")):
        raise ResearchError("Source path is not allowed.")
    full = (_ROOT / path).resolve()
    if not full.is_relative_to(_ROOT) or not full.is_file():
        raise ResearchError("Source path is not allowed.")
    owner, repo, tag = _RELEASE
    return f"https://github.com/{owner}/{repo}/blob/{tag}/{rel}"


def _source(label: str, label_zh: str, href: str) -> dict[str, str] | None:
    url = httpx.URL(href)
    if url.scheme != "https" or url.host not in _SOURCE_HOSTS or url.userinfo:
        return None
    return {"label": label, "label_zh": label_zh, "href": str(url.copy_with(fragment=None))}


def _shell(row: dict[str, Any], *, verified: bool) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "title_zh": row["title_zh"],
        "method": row["method"],
        "method_zh": row["method_zh"],
        "scope": row["scope"],
        "scope_zh": row["scope_zh"],
        "semantics": row["semantics"],
        "comparison": row["comparison"],
        "gold": False,
        "verified": verified,
        "runnable": False,
        "metrics": [],
        "cli": list(row["cli"]),
        "dataset_path": row["dataset"],
        "sources": [],
        "reports": [],
        "columns": [],
        "rows": [],
    }


def _study(row: dict[str, Any]) -> dict[str, Any]:
    loaded = [(report, _load(report["evidence"], report["sha256"])) for report in row["reports"]]
    metrics, columns, rows, extra = project_study(row["replay"], loaded)
    sources = [
        item
        for item in (_source(s["label"], s["label_zh"], s["href"]) for s in row["sources"])
        if item
    ]
    sources.append(_source("Dataset fixture", "数据清单", _blob(row["dataset"])) or {})
    for doc in row["docs"]:
        sources.append({"label": Path(doc).name, "label_zh": Path(doc).name, "href": _blob(doc)})
    for item in extra:
        source = _source(item["label"], item["label_zh"], item["href"])
        if source:
            sources.append(source)
    reports = [
        {
            "id": report["id"],
            "label": report["label"],
            "label_zh": report["label_zh"],
            "sha256": report["sha256"],
            "release_url": _report_url(report["evidence"]),
            "asset": report["asset"],
        }
        for report, _payload in loaded
    ]
    view = _shell(row, verified=True)
    view.update(
        {
            "gold": _confirmed_gold(row, loaded),
            "metrics": metrics,
            "sources": [s for s in sources if s.get("href")],
            "reports": reports,
            "columns": columns,
            "rows": rows,
        }
    )
    return view


def _confirmed_gold(row: dict[str, Any], loaded: list[tuple[dict[str, Any], Any]]) -> bool:
    if row["id"] != "livingdocbench-v1-offline" or not row.get("gold"):
        return False
    payload = loaded[0][1]
    stage0 = payload["evidence"]["stage0"]
    return (
        payload.get("report") == "LivingDocBench v1 Scorecard"
        and payload.get("mode") == "offline"
        and payload.get("status") == "complete"
        and stage0.get("checks") == 306
        and not stage0.get("failures")
        and payload["verification"].get("ok") is True
        and payload["verification"].get("verified_pairs") == 5
    )


async def _fetch(client: httpx.AsyncClient, url: str) -> bytes:
    try:
        async with client.stream("GET", url, follow_redirects=False) as response:
            if response.status_code != 200:
                raise ReleaseUnavailable("Pinned GitHub evidence is not available.")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > _MAX_BYTES:
                    raise ResearchError("GitHub evidence exceeds the size cap.")
                data.extend(chunk)
            return bytes(data)
    except httpx.HTTPError as exc:
        raise ReleaseUnavailable("Could not download pinned GitHub evidence.") from exc
