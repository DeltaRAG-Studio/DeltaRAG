"""Production smoke for the v0.3.0 Full stack.

Starts nothing by itself. Point it at ParadeDB, Qdrant, RustFS, Redis, and
Docling Serve, then it ingests a 24-page illustrated PDF through the official
sidecar, checks page reuse, Docling-failure fallback, historical page numbers,
a picture blob, Streamable HTTP MCP, tenant isolation, and recovery after the
API process is killed mid-ingest.

No vision-provider key is configured in this workspace, so embeddings use the
deterministic mock embedder and the run makes no paid model calls.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pymupdf
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
LOG = Path(os.getenv("TMPDIR", "/tmp")) / "deltarag-v030-smoke-api.log"


def _open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _png(color: tuple[int, int, int] = (20, 40, 120)) -> bytes:
    picture = io.BytesIO()
    Image.new("RGB", (480, 320), color).save(picture, format="PNG")
    return picture.getvalue()


def _pdf(pages: int, marker: str) -> bytes:
    picture = _png()
    with pymupdf.open() as pdf:
        for number in range(1, pages + 1):
            page = pdf.new_page()
            text = f"Handbook page {number}. {marker if number == 12 else 'Stable clause.'}"
            page.insert_text((48, 72), text)
            page.insert_image(pymupdf.Rect(48, 120, 528, 440), stream=picture)
        return pdf.tobytes()


def _settings() -> dict[str, str]:
    settings = {
        "postgres": os.getenv(
            "DELTARAG_TEST_POSTGRES_DSN",
            "postgresql://deltarag:deltarag@127.0.0.1:55432/deltarag",
        ),
        "qdrant": os.getenv("DELTARAG_TEST_QDRANT_URL", "http://127.0.0.1:26333"),
        "redis": os.getenv("DELTARAG_TEST_REDIS_URL", "redis://127.0.0.1:26379/0"),
        "s3": os.getenv("DELTARAG_TEST_S3_ENDPOINT", "http://127.0.0.1:29000"),
        "docling": os.getenv("DELTARAG_DOCLING_SERVE_URL", "http://127.0.0.1:15001"),
    }
    checks = {
        "postgres": ("127.0.0.1", 55432),
        "qdrant": ("127.0.0.1", 26333),
        "redis": ("127.0.0.1", 26379),
        "s3": ("127.0.0.1", 29000),
        "docling": ("127.0.0.1", 15001),
    }
    missing = [name for name, (host, port) in checks.items() if not _open(host, port)]
    if missing:
        print(json.dumps({
            "status": "blocked",
            "missing": missing,
            "start": "sh scripts/v030_ga_smoke.sh",
            "vision_model": "unavailable",
            "reason": (
                "No vision provider key is configured. The smoke uses Docling Serve "
                "for parsing and the mock embedder for vectors."
            ),
        }, indent=2))
        raise SystemExit(2)
    return settings


def _serve() -> None:
    import uvicorn

    from deltarag.config import load_config
    from deltarag.engine.service import DeltaRAGService
    from deltarag.interfaces.api import create_app

    cfg = load_config()
    cfg.lab.async_ingest_pipeline = False
    cfg.models.reranker.provider = "none"
    uvicorn.run(
        create_app(DeltaRAGService(cfg)),
        host="127.0.0.1",
        port=int(os.environ["SMOKE_PORT"]),
        log_level="warning",
    )


class Api:
    def __init__(self, settings: dict[str, str]) -> None:
        self.settings = settings
        self.port = 0
        self.proc: subprocess.Popen[bytes] | None = None
        self.log = LOG.open("ab")

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, docling: str) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        env = os.environ.copy()
        env.update({
            "DELTARAG_STORAGE_BACKEND": "postgres",
            "DELTARAG_POSTGRES_DSN": self.settings["postgres"],
            "DELTARAG_CAS_DIR": str(Path(os.getenv("TMPDIR", "/tmp")) / "deltarag-v030-smoke-cas"),
            "DELTARAG_OBJECT_STORE": "rustfs_s3",
            "DELTARAG_S3_ENDPOINT": self.settings["s3"],
            "RUSTFS_ACCESS_KEY": "deltarag",
            "RUSTFS_SECRET_KEY": "deltaragsecret",
            "DELTARAG_VECTOR_BACKEND": "qdrant",
            "DELTARAG_QDRANT_URL": self.settings["qdrant"],
            "DELTARAG_CACHE_BACKEND": "redis",
            "DELTARAG_REDIS_URL": self.settings["redis"],
            "DELTARAG_EMBED_PROVIDER": "mock",
            "DELTARAG_EMBEDDING_DIM": "1024",
            "DELTARAG_RERANK_PROVIDER": "none",
            "DELTARAG_HOST": "127.0.0.1",
            "DELTARAG_PORT": str(self.port),
            "DELTARAG_DOCLING_SERVE_URL": docling,
            "SMOKE_PORT": str(self.port),
        })
        self.proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--serve"],
            cwd=ROOT,
            env=env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        self._wait_ready()

    def _wait_ready(self) -> None:
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.proc and self.proc.poll() is not None:
                raise RuntimeError(f"API exited {self.proc.returncode}; see {LOG}")
            try:
                response = httpx.get(f"{self.base}/api/v1/system/health", timeout=1)
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        raise TimeoutError(f"API did not become healthy; see {LOG}")

    def stop(self, *, kill: bool) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        os.kill(self.proc.pid, signal.SIGKILL if kill else signal.SIGTERM)
        try:
            self.proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            os.kill(self.proc.pid, signal.SIGKILL)
            self.proc.wait(timeout=10)


def _pages(chunks: list[dict]) -> list[int]:
    return sorted({chunk["page_num"] for chunk in chunks if isinstance(chunk.get("page_num"), int)})


async def _mcp_search(base: str, token: str) -> dict:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    headers = {"Authorization": f"Bearer {token}"}
    image = {"filename": "query.png", "data_base64": base64.b64encode(_png((180, 40, 40))).decode()}
    file = {
        "filename": "question.txt",
        "data_base64": base64.b64encode(b"Revision B").decode(),
    }
    async with (
        httpx2.AsyncClient(headers=headers, trust_env=False, timeout=60) as http,
        streamable_http_client(f"{base}/mcp/", http_client=http) as (read, write),
        ClientSession(read, write, read_timeout_seconds=60) as mcp,
    ):
        await mcp.initialize()
        result = await mcp.call_tool("search_latest", {
            "query": "Revision B",
            "attachments": [image, file],
        })
    content = result.content[0]
    payload = json.loads(content.text)
    hits = payload.get("results") or payload.get("hits") or []
    return {"hits": len(hits), "error": bool(getattr(result, "is_error", False))}


async def _run(settings: dict[str, str]) -> dict[str, object]:
    api = Api(settings)
    report: dict[str, object] = {
        "docling": settings["docling"],
        "vision_model": "mock",
        "paid_calls": 0,
        "statuses": [],
    }
    try:
        api.start(settings["docling"])
        async with httpx.AsyncClient(base_url=api.base, timeout=600, trust_env=False) as client:
            registered = await client.post("/api/v1/auth/register", json={
                "email": "smoke@example.com", "username": "smoke", "password": "password123",
            })
            assert registered.status_code == 200, registered.text
            token = registered.json()["token"]
            client.headers["Authorization"] = f"Bearer {token}"
            revision_a = _pdf(24, "Revision A")
            revision_b = _pdf(24, "Revision B")
            first = await client.post(
                "/api/v1/collections/default/documents/upsert-file",
                files={"file": ("handbook-v1.pdf", revision_a, "application/pdf")},
                data={"external_id": "handbook.pdf", "title": "Handbook"},
            )
            assert first.status_code == 200, first.text
            second = await client.post(
                "/api/v1/collections/default/documents/upsert-file",
                files={"file": ("handbook-v2.pdf", revision_b, "application/pdf")},
                data={"external_id": "handbook.pdf", "title": "Handbook"},
            )
            assert second.status_code == 200, second.text
            body = second.json()
            report["version"] = body["version"]
            report["reused"] = body["summary"]["reused"]
            report["pages_skipped"] = body["summary"]["pages_skipped"]
            assert body["version"] == 2
            assert body["summary"]["reused"] > 0
            assert body["summary"]["pages_skipped"] > 0
            lineage = body["lineage_id"]
            tree = await client.get(f"/api/v1/collections/default/lineages/{lineage}/tree")
            previous = await client.get(
                f"/api/v1/collections/default/lineages/{lineage}/tree", params={"version": 1},
            )
            assert tree.status_code == 200 and previous.status_code == 200
            current_chunks = tree.json()["chunks"]
            previous_chunks = previous.json()["chunks"]
            report["page_numbers"] = _pages(current_chunks)
            report["historical_page_numbers"] = _pages(previous_chunks)
            assert report["page_numbers"] and report["historical_page_numbers"]
            assert any("Revision B" in chunk.get("text_content", "") for chunk in current_chunks)
            assert any("Revision A" in chunk.get("text_content", "") for chunk in previous_chunks)
            pictures = [
                chunk for chunk in current_chunks
                if chunk.get("modality") == "visual_region" and chunk.get("blob_uri")
            ]
            report["visual_regions"] = len(pictures)
            if pictures:
                blob = pictures[0]["blob_uri"].removeprefix("blobs/")
                image = await client.get(f"/blobs/{blob}")
                report["picture_status"] = image.status_code
                report["picture_png"] = image.content.startswith(b"\x89PNG")
                assert image.status_code == 200 and image.content.startswith(b"\x89PNG")

            async def one(index: int) -> int:
                if index % 2:
                    response = await client.get("/api/v1/collections/default/documents")
                else:
                    response = await client.post("/api/v1/collections/default/search", json={
                        "query": "Revision B" if index % 4 == 0 else "Stable clause",
                        "top_k": 3,
                    })
                return response.status_code

            codes = list(await asyncio.gather(*(one(index) for index in range(8))))
            report["search_statuses"] = codes
            assert set(codes) == {200}
            outsider = await client.post("/api/v1/auth/register", json={
                "email": "outsider@example.com", "username": "outsider", "password": "password123",
            })
            assert outsider.status_code == 200, outsider.text
            isolated = await client.get(
                "/api/v1/collections/default/documents",
                headers={"Authorization": f"Bearer {outsider.json()['token']}"},
            )
            report["tenant_isolation"] = isolated.status_code
            assert isolated.status_code == 403
            key = await client.post("/api/v1/api-keys", json={
                "name": "smoke", "scopes": ["search:read"],
            })
            assert key.status_code == 200, key.text
            denied = await client.post("/mcp/", headers={"Authorization": "Bearer wrong"})
            report["mcp_unauthorized"] = denied.status_code
            assert denied.status_code == 401
            report["mcp"] = await _mcp_search(api.base, key.json()["plaintext"])
            assert report["mcp"]["hits"] > 0 and not report["mcp"]["error"]

        api.stop(kill=False)
        api.start("http://127.0.0.1:9")
        async with httpx.AsyncClient(base_url=api.base, timeout=180, trust_env=False) as client:
            signed = await client.post("/api/v1/auth/login", json={
                "email": "smoke@example.com", "password": "password123",
            })
            assert signed.status_code == 200, signed.text
            client.headers["Authorization"] = f"Bearer {signed.json()['token']}"
            # A one-page edit forces the sidecar call. When that call fails, the
            # page cache is replanned under the PyMuPDF signature, so none of the
            # Docling Serve pages are reused.
            changed = _pdf(24, "Revision C")
            reparsed = await client.post(
                "/api/v1/collections/default/documents/upsert-file",
                files={"file": ("handbook-v3.pdf", changed, "application/pdf")},
                data={"external_id": "handbook.pdf", "title": "Handbook"},
            )
            assert reparsed.status_code == 200, reparsed.text
            report["fallback_version"] = reparsed.json()["version"]
            report["fallback_pages_skipped"] = reparsed.json()["summary"]["pages_skipped"]
            assert reparsed.json()["version"] == 3
            assert reparsed.json()["summary"]["pages_skipped"] == 0
            repeated = await client.post(
                "/api/v1/collections/default/documents/upsert-file",
                files={"file": ("handbook-v3.pdf", changed, "application/pdf")},
                data={"external_id": "handbook.pdf", "title": "Handbook"},
            )
            assert repeated.status_code == 200, repeated.text
            report["fallback_cache_pages_skipped"] = repeated.json()["summary"]["pages_skipped"]
            assert repeated.json()["summary"]["pages_skipped"] > 0
            fallback = await client.post(
                "/api/v1/collections/default/documents/upsert-file",
                files={"file": ("fallback.pdf", _pdf(2, "Fallback"), "application/pdf")},
                data={"external_id": "fallback.pdf", "title": "Fallback"},
            )
            assert fallback.status_code == 200, fallback.text
            report["fallback_isolated"] = True

        api.stop(kill=False)
        api.start(settings["docling"])
        async with httpx.AsyncClient(base_url=api.base, timeout=180, trust_env=False) as client:
            signed = await client.post("/api/v1/auth/login", json={
                "email": "smoke@example.com", "password": "password123",
            })
            assert signed.status_code == 200, signed.text
            client.headers["Authorization"] = f"Bearer {signed.json()['token']}"
            queued = await client.post(
                "/api/v1/collections/default/documents/upsert-file-async",
                files={"file": ("async.pdf", _pdf(4, "Async"), "application/pdf")},
                data={"external_id": "async.pdf", "title": "Async"},
            )
            assert queued.status_code == 202, queued.text
            job_id = queued.json()["job_id"]
            await asyncio.sleep(1)
            api.stop(kill=True)
            api.start(settings["docling"])
            client.base_url = httpx.URL(api.base)
            deadline = time.time() + 240
            status = "missing"
            while time.time() < deadline:
                row = await client.get(f"/api/v1/collections/default/ingest-jobs/{job_id}")
                assert row.status_code == 200, row.text
                status = row.json()["status"]
                if status in {"READY", "COMMITTED", "FAILED"}:
                    report["async_error"] = row.json().get("error_message", "")
                    break
                await asyncio.sleep(3)
            report["async_status"] = status
            assert status in {"READY", "COMMITTED"}, report.get("async_error")
            found = await client.post("/api/v1/collections/default/search", json={
                "query": "Revision C", "top_k": 3,
            })
            assert found.status_code == 200 and found.json()["hits"]
            listed = await client.get("/api/v1/collections/default/documents")
            ids = [item["external_id"] for item in listed.json()]
            report["documents"] = ids
            assert ids.count("handbook.pdf") == 1
            assert ids.count("async.pdf") == 1
    finally:
        api.stop(kill=True)
        api.log.close()
    report["status"] = "passed"
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    if args.serve:
        _serve()
        return
    print(json.dumps(asyncio.run(_run(_settings())), indent=2))


if __name__ == "__main__":
    main()
