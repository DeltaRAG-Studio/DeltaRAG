from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx

DATASETS_DIR = Path(__file__).resolve().parent / "datasets"

BEIR_URLS = {
    "scifact": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip",
    "nfcorpus": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nfcorpus.zip",
    "fiqa": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/fiqa.zip",
}


async def download_beir(client: httpx.AsyncClient, name: str, url: str) -> None:
    target_dir = DATASETS_DIR / name
    if (target_dir / "corpus.jsonl").exists() and (target_dir / "queries.jsonl").exists():
        print(f"[BEIR] {name} already extracted at {target_dir}")
        return
    zip_path = DATASETS_DIR / f"{name}.zip"
    if not zip_path.exists() or zip_path.stat().st_size < 10_000:
        print(f"[BEIR] Downloading {name} from {url} ...")
        async with client.stream("GET", url, follow_redirects=True) as resp:
            resp.raise_for_status()
            with zip_path.open("wb") as f:
                async for chunk in resp.aiter_bytes(65536):
                    f.write(chunk)
    print(f"[BEIR] Extracting {zip_path} ...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(DATASETS_DIR)
    print(f"[BEIR] {name} ready at {target_dir}")


async def download_vidore_tatdqa(
    client: httpx.AsyncClient, target_unique_pages: int = 50
) -> None:
    """Download official ViDoRe TAT-DQA (vidore/tatdqa_test) real PDF page images + queries."""
    out_dir = DATASETS_DIR / "vidore_tatdqa"
    img_dir = out_dir / "images"
    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if len(existing.get("pages", [])) >= target_unique_pages:
            print(f"[ViDoRe] vidore/tatdqa_test already ready ({len(existing['pages'])} pages)")
            return

    img_dir.mkdir(parents=True, exist_ok=True)
    pages_by_key: dict[str, dict[str, Any]] = {}
    queries: list[dict[str, Any]] = []

    offset = 0
    page_size = 50
    while len(pages_by_key) < target_unique_pages and offset < 500:
        url = (
            "https://datasets-server.huggingface.co/rows"
            f"?dataset=vidore/tatdqa_test&config=default&split=test&offset={offset}&length={page_size}"
        )
        resp = await client.get(url)
        resp.raise_for_status()
        rows = resp.json().get("rows") or []
        if not rows:
            break
        for item in rows:
            row = item.get("row") or {}
            fname = str(row.get("image_filename") or "")
            page_no = str(row.get("page") or "1")
            query_text = str(row.get("query") or "").strip()
            answer = str(row.get("answer") or "").strip()
            img_info = row.get("image") or {}
            img_url = str(img_info.get("src") or "")
            if not fname or not query_text or not img_url:
                continue
            doc_key = f"{Path(fname).stem}_p{page_no}"
            if doc_key not in pages_by_key:
                if len(pages_by_key) >= target_unique_pages:
                    continue
                img_file = img_dir / f"{doc_key}.jpg"
                if not img_file.exists():
                    img_resp = await client.get(img_url, follow_redirects=True)
                    img_resp.raise_for_status()
                    img_file.write_bytes(img_resp.content)
                pages_by_key[doc_key] = {
                    "doc_id": doc_key,
                    "source_pdf": fname,
                    "page": page_no,
                    "image_path": str(img_file),
                }
                queries.append(
                    {
                        "query_id": f"tatdqa_{item.get('row_idx', len(queries))}",
                        "query": query_text,
                        "answer": answer,
                        "relevant_doc_id": doc_key,
                    }
                )
        offset += page_size

    manifest = {
        "dataset": "vidore/tatdqa_test",
        "source_url": "https://huggingface.co/datasets/vidore/tatdqa_test",
        "pages": list(pages_by_key.values()),
        "queries": queries,
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(
        f"[ViDoRe] Downloaded {len(manifest['pages'])} unique financial PDF pages & "
        f"{len(manifest['queries'])} official QA queries -> {manifest_path}"
    )


async def main() -> None:
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=120.0) as client:
        for name, url in BEIR_URLS.items():
            await download_beir(client, name, url)
        await download_vidore_tatdqa(client, target_unique_pages=50)


if __name__ == "__main__":
    asyncio.run(main())
